"""V8 tests: real image encoding, simulated Telegram Bot API and signed API boundary."""
import io,json,os,tempfile,unittest,threading,time
from unittest.mock import patch
from PIL import Image
import emoji_server as s
import emoji_v8 as v
from emoji_registry import Registry
from test_emoji_studio import image_blob

class V8(unittest.TestCase):
    def setUp(self):
        self.old_sync=s.app.config.get('TEST_SYNC_JOBS');s.app.config['TEST_SYNC_JOBS']=True
        self.addCleanup(lambda:s.app.config.update(TEST_SYNC_JOBS=self.old_sync))
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.registry=Registry(os.path.join(self.temp.name,'v8.sqlite'))
        self.packdb={};self.sent=[];self.calls=[];self.uploads=[];self.documents=[];self.counter=0
        v.SESSION.clear();v.PENDING.clear();s._chat_states.clear();s._seen.clear()
        for p in [patch.object(v,'REGISTRY',self.registry),patch.object(s,'telegram',side_effect=self.tg),patch.object(s,'native_file',side_effect=lambda f:self.files[f]),patch.object(s,'upload_sticker',side_effect=self.upload),patch.object(s,'native_document',side_effect=self.document),patch.dict(os.environ,{'BOT_WEBHOOK_SECRET':'testsecret'})]:
            p.start();self.addCleanup(p.stop)
        self.files={'photo':image_blob()}
        self.client=s.app.test_client()
    def upload(self,uid,blob,kind):
        fid='f'+str(len(self.uploads));self.uploads.append((uid,blob,kind));return fid
    def document(self,chat,blob,filename,mime):
        self.documents.append((chat,blob,filename,mime));return {'result':{'document':{'file_id':'result'}}}
    def tg(self,method,data):
        self.calls.append((method,data))
        if method=='getMe':return {'result':{'username':'studio_test_bot'}}
        if method=='sendMessage':self.sent.append(data);return {'ok':True}
        if method=='getStickerSet':return {'result':self.packdb[data['name']]}
        def st(x):
            return {'file_id':x['sticker'],'file_unique_id':x['sticker'],'emoji':x['emoji_list'][0],'is_video':x['format']=='video','is_animated':x['format']=='animated','type':'custom_emoji'}
        if method=='createNewStickerSet':
            self.packdb[data['name']]={'title':data['title'],'sticker_type':data['sticker_type'],'stickers':[st(x) for x in data['stickers']]}
        if method=='addStickerToSet':self.packdb[data['name']]['stickers'].append(st(data['sticker']))
        if method=='setStickerSetTitle':self.packdb[data['name']]['title']=data['title']
        if method=='deleteStickerFromSet':
            for p in self.packdb.values():p['stickers']=[x for x in p['stickers'] if x['file_id']!=data['sticker']]
        if method=='setStickerPositionInSet':
            for p in self.packdb.values():
                for i,x in enumerate(p['stickers']):
                    if x['file_id']==data['sticker']:
                        p['stickers'].insert(data['position'],p['stickers'].pop(i));break
        return {'ok':True,'result':True}
    def post(self,uid=123,**message):
        self.counter+=1
        r=self.client.post('/telegram/webhook',headers={'X-Telegram-Bot-Api-Secret-Token':'testsecret'},json={'update_id':self.counter,'message':{'from':{'id':uid},'chat':{'id':uid,'type':'private'},**message}})
        self.assertEqual(r.status_code,200)
        if r.is_json and r.json.get('method')=='sendMessage':self.sent.append(r.json)
    def tap(self,data,uid=123,chat=None):
        self.counter+=1
        r=self.client.post('/telegram/webhook',headers={'X-Telegram-Bot-Api-Secret-Token':'testsecret'},json={'update_id':self.counter,'callback_query':{'id':str(self.counter),'from':{'id':uid},'message':{'chat':{'id':uid if chat is None else chat,'type':'private'}},'data':data}})
        self.assertEqual(r.status_code,200)
        if r.is_json and r.json.get('method')=='sendMessage':self.sent.append(r.json)
    def photo(self,uid=123,caption='😎'):
        self.post(uid,photo=[{'file_id':'photo'}],caption=caption)
    def active(self,uid=123):return self.registry.active(uid)
    def test_auto_create_append_switch(self):
        self.post(text='/start');self.assertIn('V8.0',self.sent[-1]['text'])
        self.photo();p=self.active();self.assertIsNotNone(p);name=p['name']
        self.assertEqual(self.packdb[name]['stickers'][0]['emoji'],'😎')
        im=Image.open(io.BytesIO(self.uploads[0][1]));self.assertEqual(im.size,(100,100));self.assertEqual(self.uploads[0][2],'static')
        self.photo();self.assertEqual(len(self.packdb[name]['stickers']),2)
        self.tap('v8:new');self.tap('v8:newkind:regular');self.photo()
        other=self.active()['name'];self.assertNotEqual(name,other);self.assertEqual(self.packdb[other]['sticker_type'],'regular')
        self.assertEqual(Image.open(io.BytesIO(self.uploads[-1][1])).size,(512,512))
        self.tap('v8:select:'+self.registry.token(name));self.photo()
        self.assertEqual(len(self.packdb[name]['stickers']),3);self.assertEqual(len(self.packdb[other]['stickers']),1)
        self.assertEqual(sum(m=='createNewStickerSet' for m,d in self.calls),2)
    def test_rejected_file_id_retries_direct_attachment(self):
        original=self.tg;first=[True]
        def bad_once(method,data):
            if method=='createNewStickerSet' and first[0]:
                first[0]=False
                raise s.TelegramAPIError(method,400,'Bad Request: STICKER_FILE_INVALID')
            return original(method,data)
        def direct(method,data,attachments):
            self.assertTrue(attachments)
            self.assertEqual(data['stickers'][0]['sticker'],'attach://sticker_file_0')
            blob,fmt=attachments['sticker_file_0'];self.assertEqual(fmt,'static')
            self.assertEqual(Image.open(io.BytesIO(blob)).size,(100,100))
            data={**data,'stickers':[{**data['stickers'][0],'sticker':'replacement_file'}]}
            return original(method,data)
        with patch.object(s,'telegram',side_effect=bad_once),patch.object(s,'telegram_stickers',side_effect=direct) as fallback:
            self.photo()
            self.assertTrue(self.active());fallback.assert_called_once()
    def test_native_ai_download_link_preserves_alpha(self):
        im=Image.new('RGBA',(64,64),(0,0,0,0));im.putpixel((32,32),(255,0,0,255));b=io.BytesIO();im.save(b,'PNG')
        self.files['photo']=b.getvalue()
        self.tap('v8:tool:ai');self.photo()
        response=self.sent[-1];rows=response['reply_markup']['inline_keyboard']
        url=next(x['url'] for row in rows for x in row if 'url' in x)
        r=self.client.get('/api/export-file/'+url.rsplit('/',1)[-1]);self.assertEqual(r.status_code,200)
        self.assertEqual(r.data,self.documents[-1][1]);self.assertEqual(Image.open(io.BytesIO(r.data)).getpixel((0,0))[3],0)
    def test_native_buttons(self):
        for label in v.ROOT_MENU:
            self.post(text=label);self.assertTrue(self.sent[-1]['text'])
            self.assertIn('inline_keyboard',self.sent[-1]['reply_markup'])
        for action in ('new','list:0:0','tool:ai','tool:emoji','tool:sticker','tool:video_sticker','tool:original','tool:gif','tool:png','mosaic','restore'):
            self.tap('v8:'+action)
            self.assertNotIn('操作失敗',self.sent[-1]['text'])
    def test_copy_rename_delete_restore_hide(self):
        self.photo();self.photo();p=self.active();n=p['name'];t=self.registry.token(n)
        self.tap('v8:rename:'+t);self.post(text='新的名稱');self.assertEqual(self.packdb[n]['title'],'新的名稱')
        self.tap('v8:reorder:'+t);self.post(text='2 1');self.assertEqual(self.packdb[n]['stickers'][0]['file_id'],'f1')
        self.tap('v8:delete:'+t);self.post(text='1');self.assertEqual(len(self.packdb[n]['stickers']),1)
        self.tap('v8:undo');self.assertEqual(len(self.packdb[n]['stickers']),2)
        self.tap('v8:copy:'+t);self.assertNotEqual(self.active()['name'],n);self.assertEqual(len(self.packdb[self.active()['name']]['stickers']),2)
        self.tap('v8:hide:'+t);self.assertTrue(self.registry.get(123,n)['hidden'])
        self.tap('v8:unhide:'+t);self.assertFalse(self.registry.get(123,n)['hidden'])
    def test_backup_and_isolation(self):
        self.photo();p=self.active();n=p['name'];t=self.registry.token(n)
        self.photo(uid=999);other=self.active(999)['name']
        self.tap('v8:select:'+t,uid=999);self.assertEqual(self.active(999)['name'],other)
        before=len(self.calls);self.tap('v8:select:'+t,uid=123,chat=999);self.assertEqual(before,len(self.calls))
        self.tap('v8:backup');blob=self.documents[-1][1];data=json.loads(blob)
        self.assertEqual(data['active'],n);self.assertNotIn(other,blob.decode())
        # Simulate restart with a new empty index. Restore cannot import another user's pack.
        data['packs'].append({'name':other,'title':'forged','kind':'custom_emoji'})
        empty=Registry(os.path.join(self.temp.name,'empty.sqlite'))
        with patch.object(v,'REGISTRY',empty):
            self.tap('v8:restore');self.files['backup']=json.dumps(data).encode();self.post(document={'file_id':'backup'})
            self.assertEqual(empty.active(123)['name'],n);self.assertIsNone(empty.get(123,other))
    def test_mosaic_and_original(self):
        self.tap('v8:mosaic');self.post(text='2x2');self.photo()
        self.assertEqual(len(self.packdb[self.active()['name']]['stickers']),4)
        self.tap('v8:tool:original');self.post(sticker={'file_id':'photo','is_video':False})
        self.assertEqual(self.documents[-1][1],self.files['photo'])
    def test_cross_platform_exports(self):
        for kind,(size,fmt,limit) in v.STATIC_PRESETS.items():
            blob,filename,mime=v.convert_media(self.files['photo'],kind)
            im=Image.open(io.BytesIO(blob));self.assertEqual(im.size,(size,size));self.assertEqual(im.format,fmt);self.assertLessEqual(len(blob),limit)
            self.tap('v8:tool:'+kind);self.photo();self.assertEqual(self.documents[-1][1],blob)
        buf=io.BytesIO();im=Image.new('RGB',(10,10),'red');im.save(buf,'GIF',save_all=True,append_images=[Image.new('RGB',(10,10),'blue')],duration=100,loop=0)
        with self.assertRaises(v.MediaError):v.convert_media(buf.getvalue(),'whatsapp')
    def test_async_job_receipt_and_status_while_blocked(self):
        with s._JOBS_LOCK:s._JOBS.clear()
        s.app.config['TEST_SYNC_JOBS']=False
        started=threading.Event();release=threading.Event()
        def wait_file(fid):
            started.set()
            if not release.wait(8):raise RuntimeError('test timeout')
            return self.files[fid]
        with patch.object(s,'native_file',side_effect=wait_file):
            a=time.monotonic();self.photo();self.assertLess(time.monotonic()-a,1)
            self.assertIn('已收到',self.sent[-1]['text']);self.assertTrue(started.wait(2))
            self.post(text='/status');self.assertIn('正在處理',self.sent[-1]['text'])
            a=time.monotonic();self.post(text='/start');self.assertLess(time.monotonic()-a,1)
            self.assertEqual(self.client.get('/healthz').status_code,200)
            self.photo();self.assertIn('正在處理',self.sent[-1]['text'])
            release.set();s._JOB_QUEUE.join()
            self.post(text='/status');self.assertIn('已建立',self.sent[-1]['text'])
            self.assertEqual(len(self.packdb),1)
        with s._JOBS_LOCK:s._JOBS.clear()

    def test_miniapp_registry(self):
        self.photo();n=self.active()['name']
        self.assertEqual(self.client.post('/api/v8/packs',json={}).status_code,401)
        with patch.object(s,'verified_user',return_value=123):
            j=self.client.post('/api/v8/packs',json={'action':'list'}).json
            self.assertEqual(j['active'],n);self.assertEqual(len(j['packs']),1)
            self.assertEqual(self.client.post('/api/v8/packs',json={'action':'select','name':n}).status_code,200)
        with patch.object(s,'verified_user',return_value=999):
            self.assertEqual(self.client.post('/api/v8/packs',json={'action':'import','name':n}).status_code,422)

if __name__=='__main__':unittest.main()
