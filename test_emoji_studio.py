"""Local tests, including real CPU inference and actual ffmpeg encoding."""
import io
import os
import unittest
import tempfile
import emoji_v8 as v8
from emoji_registry import Registry
from unittest.mock import patch
from PIL import Image,ImageDraw
import emoji_server as s
from emoji_features import convert_media,MediaError

def image_blob():
    im=Image.new('RGB',(400,320),'white')
    ImageDraw.Draw(im).ellipse((85,35,315,285),fill='red')
    b=io.BytesIO();im.save(b,'PNG');return b.getvalue()

class TestStudio(unittest.TestCase):
    def setUp(self):
        self.old_sync=s.app.config.get('TEST_SYNC_JOBS');s.app.config['TEST_SYNC_JOBS']=True
        self.addCleanup(lambda:s.app.config.update(TEST_SYNC_JOBS=self.old_sync))
        self.blob=image_blob(); self.client=s.app.test_client()
        s._chat_states.clear();s._seen.clear();v8.SESSION.clear();v8.PENDING.clear()
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        registry=patch.object(v8,'REGISTRY',Registry(os.path.join(self.tmp.name,'test.sqlite3')))
        registry.start();self.addCleanup(registry.stop)
    def test_health_home(self):
        self.assertEqual(self.client.get('/healthz').data,b'ok')
        with self.client.get('/') as response: self.assertIn(b'V8.0',response.data)
    def test_converts(self):
        for k,magic,mime in [('emoji',b'\x1a\x45\xdf\xa3','video/webm'),('sticker',b'RIFF','image/webp'),('png',b'\x89PNG','image/png'),('gif',b'GIF','image/gif'),('webp',b'RIFF','image/webp'),('video_sticker',b'\x1a\x45\xdf\xa3','video/webm')]:
            x,n,m=convert_media(self.blob,k)
            self.assertTrue(x.startswith(magic),k)
            self.assertEqual(m,mime)
            if k in ('emoji','video_sticker'): self.assertLessEqual(len(x),262144)
    def test_real_ai(self):
        data,_,_=convert_media(self.blob,'png','ai')
        im=Image.open(io.BytesIO(data))
        self.assertLess(im.getpixel((1,1))[3],30)
        self.assertGreater(im.getpixel((200,160))[3],220)
    def test_flat(self):
        data,_,_=convert_media(self.blob,'png','flat')
        im=Image.open(io.BytesIO(data))
        self.assertEqual(im.getpixel((1,1))[3],0)
        self.assertEqual(im.getpixel((200,160))[3],255)
    def test_endpoint(self):
        r=self.client.post('/api/quick-convert',data={'media':(io.BytesIO(self.blob),'a.png'),'kind':'emoji'})
        self.assertEqual(r.status_code,200);self.assertEqual(r.mimetype,'video/webm')
        r=self.client.post('/api/quick-convert',data={'media':(io.BytesIO(b'bad'),'a.png'),'kind':'emoji'})
        self.assertEqual(r.status_code,422)
    def test_transparent_download_and_chat_send(self):
        im=Image.new('RGBA',(80,80),(0,0,0,0));ImageDraw.Draw(im).ellipse((20,20,60,60),fill='red')
        b=io.BytesIO();im.save(b,'PNG');original=b.getvalue()
        with patch.object(s,'verified_user',return_value=123):
            r=self.client.post('/api/quick-convert',data={'media':(io.BytesIO(original),'alpha.png'),'kind':'png','initData':'signed'})
            self.assertEqual(r.status_code,200);token=r.headers['X-Emoji-Download-Token']
            dl=self.client.get('/api/export-file/'+token);self.assertEqual(dl.status_code,200);self.assertEqual(dl.data,r.data)
            self.assertIn('attachment',dl.headers['Content-Disposition'])
            self.assertEqual(dl.headers['Access-Control-Allow-Origin'],'https://web.telegram.org')
            self.assertEqual(Image.open(io.BytesIO(dl.data)).getpixel((0,0))[3],0)
            with patch.object(s,'native_document',return_value={'ok':True}) as doc:
                self.assertEqual(self.client.post('/api/export-send',json={'token':token,'initData':'signed'}).status_code,200)
                self.assertEqual(doc.call_args.args[1],dl.data)
        with patch.object(s,'verified_user',return_value=999):
            self.assertEqual(self.client.post('/api/export-send',json={'token':token,'initData':'signed'}).status_code,404)
        self.assertEqual(self.client.get('/api/export-file/not-a-token').status_code,404)
    def test_auth(self):
        with patch.dict(os.environ,{'BOT_WEBHOOK_SECRET':'secret'}):
            self.assertEqual(self.client.post('/telegram/webhook',json={}).status_code,403)
        self.assertEqual(self.client.post('/api/pack-manage',json={}).status_code,401)
    def test_original_export(self):
        im=Image.new('RGBA',(100,100),(0,0,0,0));ImageDraw.Draw(im).ellipse((20,20,80,80),fill='gold')
        b=io.BytesIO();im.save(b,'PNG')
        with self.client.post('/api/export',data={'frames':[(io.BytesIO(b.getvalue()),f'{i:03}.png') for i in range(30)]}) as r:
            self.assertEqual(r.status_code,200);self.assertTrue(r.data.startswith(b'\x1a\x45\xdf\xa3'))
    def test_webhook_start_without_outbound_api(self):
        data={'update_id':1001,'message':{'text':'/start','from':{'id':123},'chat':{'id':123,'type':'private'}}}
        headers={'X-Telegram-Bot-Api-Secret-Token':'secret'}
        with patch.dict(os.environ,{'BOT_WEBHOOK_SECRET':'secret'}),patch.object(s,'telegram',side_effect=AssertionError('outbound API must not be used')) as tg:
            r=self.client.post('/telegram/webhook',json=data,headers=headers)
            self.assertEqual(r.status_code,200)
            self.assertEqual(r.json['method'],'sendMessage')
            self.assertIn('V8.0.3',r.json['text'])
            self.assertIn('keyboard',r.json['reply_markup'])
            duplicate=self.client.post('/telegram/webhook',json=data,headers=headers)
            self.assertEqual(duplicate.data,b'')
            tg.assert_not_called()
    def test_every_keyboard_button_through_webhook(self):
        headers={'X-Telegram-Bot-Api-Secret-Token':'secret'}
        msg={'from':{'id':123},'chat':{'id':123,'type':'private'}}
        with patch.dict(os.environ,{'BOT_WEBHOOK_SECRET':'secret'}),patch.object(s,'telegram',return_value={'ok':True}) as tg:
            for index,(label,mode) in enumerate(s.MENU.items()):
                # Emulate actual Telegram text webhook, including emoji variation selectors.
                label=label.replace('🖼','🖼️') if mode=='sticker' else label
                response=self.client.post('/telegram/webhook',json={'update_id':2000+index,'message':{**msg,'text':label}},headers=headers)
                self.assertEqual(response.status_code,200)
                self.assertEqual(tg.call_count,0,mode)
                self.assertEqual(response.json['method'],'sendMessage')
                self.assertTrue(response.json['text'],mode)
                if mode=='studio': self.assertIn('web_app',response.json['reply_markup']['inline_keyboard'][0][0])
    def test_webhook_flow_media_and_pack(self):
        headers={'X-Telegram-Bot-Api-Secret-Token':'secret'}
        msg={'from':{'id':123},'chat':{'id':123,'type':'private'}}
        def fake(method,data):
            if method=='getMe': return {'ok':True,'result':{'username':'studio_test_bot'}}
            return {'ok':True,'result':True}
        with patch.dict(os.environ,{'BOT_WEBHOOK_SECRET':'secret'}),patch.object(s,'telegram',side_effect=fake) as tg,patch.object(s,'native_file',return_value=self.blob),patch.object(s,'upload_emoji',return_value='file'),patch.object(s,'native_document') as doc:
            def post(i,**kwargs):
                return self.client.post('/telegram/webhook',json={'update_id':3000+i,'message':{**msg,**kwargs}},headers=headers)
            r=post(1,text='✨ 動態表情');self.assertEqual(r.status_code,200)
            self.assertIn('傳送',r.json['text'])
            self.assertEqual(post(2,photo=[{'file_id':'p'}]).status_code,200)
            self.assertEqual(doc.call_args.args[3],'video/webm')
            self.assertEqual(post(3,text='📦 建立表情包').status_code,200)
            self.assertEqual(post(4,text='我的表情').status_code,200)
            self.assertEqual(post(5,photo=[{'file_id':'p'}]).status_code,200)
            create=[c.args[1] for c in tg.call_args_list if c.args[0]=='createNewStickerSet']
            self.assertEqual(len(create),1);self.assertEqual(create[0]['title'],'我的表情')
            name=create[0]['name']
            self.assertEqual(post(6,text='➕ 追加表情').status_code,200)
            self.assertEqual(post(7,text='https://t.me/addemoji/'+name).status_code,200)
            self.assertEqual(post(8,photo=[{'file_id':'p'}]).status_code,200)
            self.assertTrue(any(c.args[0]=='addStickerToSet' for c in tg.call_args_list))
    def test_native_menu_new_and_append(self):
        def fake(method,data):
            if method=='getMe':return {'ok':True,'result':{'username':'studio_test_bot'}}
            return {'ok':True,'result':True}
        msg={'from':{'id':123},'chat':{'type':'private','id':123}}
        with patch.object(s,'telegram',side_effect=fake) as tg,patch.object(s,'native_file',return_value=self.blob),patch.object(s,'upload_emoji',return_value='id1'):
            s.native_message({**msg,'text':'/start'})
            self.assertIn('keyboard',tg.call_args.args[1]['reply_markup'])
            s.native_message({**msg,'text':'📦 建立表情包'})
            s.native_message({**msg,'text':'測試'})
            s.native_message({**msg,'photo':[{'file_id':'photo'}]})
            creation=[c.args[1] for c in tg.call_args_list if c.args[0]=='createNewStickerSet']
            self.assertEqual(len(creation),1)
            name=creation[0]['name'];self.assertEqual(creation[0]['title'],'測試')
            s.native_message({**msg,'text':'➕ 追加表情'})
            s.native_message({**msg,'text':'https://t.me/addemoji/'+name})
            s.native_message({**msg,'photo':[{'file_id':'photo'}]})
            self.assertTrue(any(c.args[0]=='addStickerToSet' for c in tg.call_args_list))
    def test_pack_ownership_and_copy(self):
        msg={'from':{'id':123},'chat':{'type':'private','id':123}}
        pack={'title':'Test','stickers':[{'file_id':'abc','is_video':True}]}
        def fake(method,data):
            if method=='getMe':return {'result':{'username':'studio_test_bot'}}
            if method=='getStickerSet':return {'result':pack}
            return {'ok':True,'result':True}
        with patch.object(s,'telegram',side_effect=fake) as tg:
            with self.assertRaises(MediaError):s.native_message({**msg,'text':'/copy e17_999_abcd_by_studio_test_bot'})
            s.native_message({**msg,'text':'/copy e17_123_abcd_by_studio_test_bot'})
            self.assertTrue(any(c.args[0]=='createNewStickerSet' for c in tg.call_args_list))
    def test_native_media(self):
        msg={'from':{'id':123},'chat':{'type':'private','id':123},'photo':[{'file_id':'photo'}]}
        with patch.object(s,'telegram',return_value={'ok':True}),patch.object(s,'native_file',return_value=self.blob),patch.object(s,'native_document') as doc:
            s.legacy_native_message(msg)
            self.assertEqual(doc.call_args.args[3],'video/webm')

if __name__=='__main__':unittest.main()
