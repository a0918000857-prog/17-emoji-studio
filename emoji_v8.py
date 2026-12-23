"""V8 user-first native Telegram workflow.

Only public Telegram APIs are used. All pack mutations verify ownership, and
the previous V7 commands remain available as a compatibility path.
"""
import io
import json
import re
import secrets
import time
from PIL import Image, ImageOps
from emoji_features import MediaError, MAX_INPUT, STATIC_PRESETS, convert_media, fit_square, load_image
from emoji_registry import Registry

REGISTRY=Registry()
SESSION={}
PENDING={}
ROOT_MENU={
 '✨ 製作表情':'make','📚 我的表情包':'packs','🛠 轉換與去背':'tools',
 '🎨 進階動畫工坊':'studio',
}

def state(uid):
    v=SESSION.get(uid)
    if v and v[2]>time.monotonic(): return v[:2]
    SESSION.pop(uid,None);return ('','')

def set_state(uid,mode,detail=''):
    if len(SESSION)>=1000 and uid not in SESSION:SESSION.pop(next(iter(SESSION)))
    SESSION[uid]=(mode,detail,time.monotonic()+900)

def clear(uid): SESSION.pop(uid,None)

def keyboard():
    labels=list(ROOT_MENU)
    return {'keyboard':[[{'text':labels[0]},{'text':labels[1]}],[{'text':labels[2]},{'text':labels[3]}],[{'text':'取消'}]],'resize_keyboard':True}

def button(label,action):
    if len(action.encode())>64: raise ValueError('Callback too long')
    return {'text':label,'callback_data':action}

def link_for(name,kind):return 'https://t.me/'+('addemoji/' if kind=='custom_emoji' else 'addstickers/')+name

def input_sticker(st):
    return {'sticker':st['file_id'],'format':'video' if st.get('is_video') else 'animated' if st.get('is_animated') else 'static','emoji_list':[st.get('emoji') or '✨']}

def media_of(msg):
    for key in ('animation','video','video_note','document','sticker'):
        if msg.get(key):return msg[key]
    return msg.get('photo',[None])[-1]

def caption_emoji(raw):
    # Associated emoji are optional; use one sensible default for ordinary captions.
    matches=re.findall('[\U0001F300-\U0001FAFF\u2600-\u27BF]',raw or '')
    return list(dict.fromkeys(matches))[:20] or ['✨']

def make_static(blob,kind,adaptive=False):
    im=fit_square(load_image(blob),100 if kind=='custom_emoji' else 512)
    if adaptive:
        silhouette=Image.new('RGBA',im.size,(0,0,0,0));silhouette.putalpha(im.getchannel('A'));im=silhouette
    if im.getchannel('A').getextrema()[0]==255:
        # Keep the entire opaque artwork, with a narrow transparent margin.
        margin=2;size=im.width;inset=im.resize((size-2*margin,size-2*margin),Image.Resampling.LANCZOS)
        im=Image.new('RGBA',(size,size));im.alpha_composite(inset,(margin,margin))
    for q in (90,80,65,50):
        b=io.BytesIO();im.save(b,'WEBP',quality=q,method=4)
        if b.tell()<=512*1024:return b.getvalue()
    raise MediaError('圖片超過貼圖大小限制')

def convert_for_pack(s,uid,blob,kind,adaptive=False,emoji=None,background=False):
    if background:blob,_,_=convert_media(blob,'png','ai')
    emojis=emoji or ['✨']
    try:
        with Image.open(io.BytesIO(blob)) as img:still=getattr(img,'n_frames',1)==1
    except OSError:still=False
    if still:
        data=make_static(blob,kind,adaptive)
        return {'sticker':s.upload_sticker(uid,data,'static'),'_blob':data,'format':'static','emoji_list':emojis}
    if adaptive:raise MediaError('適應色彩表情目前請使用透明靜態圖片')
    result,_,_=convert_media(blob,'emoji' if kind=='custom_emoji' else 'video_sticker')
    return {'sticker':s.upload_sticker(uid,result,'video'),'_blob':result,'format':'video','emoji_list':emojis}

class Workflow:
    def __init__(self,s,uid,chat):
        self.s=s;self.uid=uid;self.chat=chat;self.bot=None
    def send(self,body,rows=None):
        data={'chat_id':self.chat,'text':body,'reply_markup':{'inline_keyboard':rows} if rows else keyboard()}
        return self.s.telegram('sendMessage',data)
    def bot_name(self):
        if self.bot is None:self.bot=self.s.telegram('getMe',{})['result']['username']
        return self.bot
    def owns(self,name):
        if not self.s.owns_pack(self.uid,name,self.bot_name()):raise MediaError('僅能修改本人由拾柒工坊建立的表情包')
    def fetch_pack(self,name):
        self.owns(name)
        return self.s.telegram('getStickerSet',{'name':name})['result']
    def import_name(self,value,select=False):
        name=self.s.pack_name(value);p=self.fetch_pack(name)
        return REGISTRY.remember(self.uid,name,p['title'],p.get('sticker_type','custom_emoji'),any(x.get('needs_repainting') for x in p['stickers']),select=select)
    def get_row(self,token):
        p=REGISTRY.by_token(self.uid,token)
        if not p:raise MediaError('表情包清單已失效，請重新讀取或匯入連結')
        self.owns(p['name']);return p
    def list_packs(self,hidden=False,page=0):
        packs=REGISTRY.list(self.uid,hidden);active=REGISTRY.active(self.uid)
        offset=max(0,page)*8;shown=packs[offset:offset+8]
        rows=[]
        for p in shown:
            mark='✅ ' if active and p['name']==active['name'] else ''
            rows.append([button(mark+p['title'][:45],'v8:show:'+REGISTRY.token(p['name']))])
        nav=[]
        if page>0:nav.append(button('上一頁',f'v8:list:{int(hidden)}:{page-1}'))
        if offset+8<len(packs):nav.append(button('下一頁',f'v8:list:{int(hidden)}:{page+1}'))
        if nav:rows.append(nav)
        rows.append([button('＋ 建立新包','v8:new'),button('匯入舊包','v8:import')])
        rows.append([button('備份清單','v8:backup'),button('恢復清單','v8:restore')])
        rows.append([button('顯示已隱藏' if not hidden else '返回我的表情包',f'v8:list:{int(not hidden)}:0')])
        title='已隱藏的表情包' if hidden else '我的表情包'
        text=f'{title} · {len(packs)} 組'
        if active:text+='\n目前追加至：'+active['title']
        if not packs:text+='\n沒有索引紀錄。可直接傳素材建立，或匯入先前的表情包連結。'
        return self.send(text,rows)
    def show(self,p):
        name=p['name'];live=self.fetch_pack(name);t=REGISTRY.token(name)
        p=REGISTRY.remember(self.uid,name,live['title'],live.get('sticker_type',p['kind']),p['adaptive'])
        kind=p['kind'];rows=[[{'text':'開啟 Telegram 表情包','url':link_for(name,kind)}]]
        if p['hidden']:rows.append([button('恢復顯示','v8:unhide:'+t)])
        else:
            rows.extend([[button('選為目前表情包','v8:select:'+t),button('重新命名','v8:rename:'+t)],
                         [button('複製','v8:copy:'+t),button('整包下載','v8:download:'+t)],
                         [button('編輯表情','v8:edit:'+t),button('隱藏清單','v8:hide:'+t)]])
        rows.append([button('返回清單','v8:list:0:0')])
        return self.send(live['title']+' · '+str(len(live['stickers']))+' 款',rows)
    def new_menu(self):
        clear(self.uid);self.s._chat_states.pop(self.uid,None)
        return self.send('選擇新表情包的類型。之後直接傳圖片或影片即可：',
          [[button('自訂 Emoji','v8:newkind:custom_emoji'),button('一般貼圖','v8:newkind:regular')],
           [button('適應色彩 Emoji','v8:newkind:adaptive')],[button('返回','v8:list:0:0')]])
    def tools(self):
        clear(self.uid);self.s._chat_states.pop(self.uid,None)
        return self.send('選擇轉換工具，然後傳送素材。',
         [[button('AI 去背','v8:tool:ai'),button('一般貼圖 WEBP','v8:tool:sticker')],
          [button('動態 Emoji WEBM','v8:tool:emoji'),button('動態貼圖 WEBM','v8:tool:video_sticker')],
          [button('PNG','v8:tool:png'),button('GIF','v8:tool:gif')],
          [button('原始貼圖檔案','v8:tool:original'),button('拼圖 Emoji','v8:mosaic')],
          [button('WhatsApp','v8:tool:whatsapp'),button('Signal','v8:tool:signal')],
          [button('Discord 貼圖','v8:tool:discord_sticker'),button('Discord Emoji','v8:tool:discord_emoji')]])
    def add_media(self,m,raw='',new_kind=None,custom_title=None,force_background=False):
        active=REGISTRY.active(self.uid)
        if new_kind:
            kind='custom_emoji' if new_kind=='adaptive' else new_kind;adaptive=new_kind=='adaptive';active=None
        elif active:kind=active['kind'];adaptive=bool(active['adaptive'])
        else:kind='custom_emoji';adaptive=False
        if not m or not m.get('file_id'):raise MediaError('請傳送圖片、影片、GIF 或貼圖')
        if m.get('file_size',0)>MAX_INPUT:raise MediaError('檔案不可超過16 MB')
        self.send('正在製作表情…')
        bg=force_background or (raw or '').strip().startswith('!')
        if m.get('is_animated') and m.get('type')==kind and not bg:
            st=input_sticker(m);st['emoji_list']=caption_emoji(raw) if raw else st['emoji_list']
        else:
            blob=self.s.native_file(m['file_id'])
            st=convert_for_pack(self.s,self.uid,blob,kind,adaptive,caption_emoji(raw),bg)
        return self.add_stickers([st],kind,adaptive,active,custom_title)
    def send_stickers(self,method,args,stickers,kind,adaptive):
        def request(items,direct=False):
            attachments={};payload=[]
            for i,st in enumerate(items):
                item={k:v for k,v in st.items() if k!='_blob'}
                if '_blob' in st and (direct or not item.get('sticker')):
                    key='sticker_file_'+str(i)
                    attachments[key]=(st['_blob'],st['format'])
                    item['sticker']='attach://'+key
                payload.append(item)
            fields={**args}
            fields['stickers' if method=='createNewStickerSet' else 'sticker']=payload if method=='createNewStickerSet' else payload[0]
            return self.s.telegram_stickers(method,fields,attachments) if attachments else self.s.telegram(method,fields)
        try:return request(stickers)
        except Exception as e:
            # Only retry a definite Telegram rejection, never timeouts or ambiguous
            # outcomes; preserve the pack name to avoid creating duplicates.
            if getattr(e,'status',None)!=400:raise
            reason=str(getattr(e,'reason','')).upper()
            if 'EMOJI_INVALID' in reason:
                return request([{**st,'emoji_list':['✨']} for st in stickers])
            if any(st.get('_blob') for st in stickers) and not any(x in reason for x in ('USER_ID','STICKERSET_NAME','STICKERSET_INVALID','TOO_MUCH')):
                try:return request(stickers,direct=True)
                except Exception as direct_error:
                    if getattr(direct_error,'status',None)!=400:raise
                    reason=str(getattr(direct_error,'reason','')).upper()
            if any(x in reason for x in ('STICKER_PNG','STICKER_FILE_INVALID','WRONG FILE IDENTIFIER','STICKER_INVALID','IMAGE DIMENSION')) and any(st.get('format')=='static' and '_blob' in st for st in stickers):
                normalized=[]
                for st in stickers:
                    if st.get('format')=='static' and '_blob' in st:
                        b=io.BytesIO();load_image(st['_blob']).save(b,'PNG',optimize=True)
                        if len(b.getvalue())<=512*1024:normalized.append({**st,'_blob':b.getvalue()})
                        else:normalized.append(st)
                    else:normalized.append(st)
                try:return request(normalized,direct=True)
                except Exception as second:
                    if getattr(second,'status',None)!=400 or adaptive:raise
                    reason2=str(getattr(second,'reason','')).upper()
                    if not any(x in reason2 for x in ('STICKER_PNG','STICKER_FILE_INVALID','WRONG FILE IDENTIFIER','STICKER_INVALID','IMAGE DIMENSION')):raise
                    converted=[]
                    for st in normalized:
                        if st.get('format')=='static' and '_blob' in st:
                            blob,_,_=convert_media(st['_blob'],'emoji' if kind=='custom_emoji' else 'video_sticker')
                            converted.append({**st,'_blob':blob,'format':'video'})
                        else:converted.append(st)
                    return request(converted,direct=True)
            raise
    def add_stickers(self,stickers,kind,adaptive,active=None,title=None):
        if active:
            name=active['name'];self.owns(name)
            for st in stickers:self.send_stickers('addStickerToSet',{'user_id':self.uid,'name':name},[st],kind,adaptive)
            new=False;title=active['title']
        else:
            name=self.s.new_pack_name(self.uid,self.bot_name())
            title=(title or ('我的 Emoji' if kind=='custom_emoji' else '我的貼圖'))[:64]
            args={'user_id':self.uid,'name':name,'title':title,'sticker_type':kind}
            if adaptive:args['needs_repainting']=True
            self.send_stickers('createNewStickerSet',args,stickers,kind,adaptive);new=True
        p=REGISTRY.remember(self.uid,name,title,kind,adaptive,select=True)
        clear(self.uid);self.s._chat_states.pop(self.uid,None)
        rows=[[{'text':'開啟表情包','url':link_for(name,kind)}],
              [button('管理目前表情包','v8:show:'+REGISTRY.token(name)),button('建立另一包','v8:new')]]
        return self.send(('已建立' if new else '已追加')+'：'+title+'\n直接繼續傳送素材，即可加入同一包。',rows)
    def copy(self,p):
        live=self.fetch_pack(p['name'])
        if not 1<=len(live['stickers'])<=40:raise MediaError('目前每次最多複製40款')
        return self.add_stickers([input_sticker(x) for x in live['stickers']],p['kind'],p['adaptive'],None,(live['title']+' 副本')[:64])
    def backup(self):
        self.s.native_document(self.chat,REGISTRY.backup(self.uid),'17-emoji-packs-backup.json','application/json')
        return self.send('請保留這個備份檔。服務清單重置時，選「恢復清單」再傳回這份檔案；Telegram 本身的表情包不會被刪除。')
    def restore(self,blob):
        try:d=json.loads(blob)
        except Exception:raise MediaError('請提供有效的表情包清單備份')
        if not isinstance(d,dict) or d.get('version')!=8 or not isinstance(d.get('packs'),list):raise MediaError('備份格式不符')
        bot=self.bot_name();count=0
        for p in d['packs'][:200]:
            if not isinstance(p,dict):continue
            name=p.get('name','')
            if not isinstance(name,str) or not self.s.owns_pack(self.uid,name,bot):continue
            try:name=self.s.pack_name(name)
            except ValueError:continue
            REGISTRY.remember(self.uid,name,str(p.get('title',name))[:64],p.get('kind'),bool(p.get('adaptive')),False)
            if p.get('hidden'):REGISTRY.hide(self.uid,name,True)
            count+=1
        if isinstance(d.get('active'),str):REGISTRY.select(self.uid,d['active'])
        clear(self.uid)
        return self.send(f'已恢復 {count} 組本人表情包索引。'),self.list_packs()
    def edit(self,p):
        live=self.fetch_pack(p['name']);t=REGISTRY.token(p['name'])
        summary='、'.join(f"{i+1}. {x.get('emoji','✨')}" for i,x in enumerate(live['stickers'][:30]))
        return self.send(live['title']+'\n'+summary+'\n可按序號改表情、移動或刪除。',[
         [button('修改代表 Emoji','v8:emojiedit:'+t),button('調整排序','v8:reorder:'+t)],
         [button('刪除單款','v8:delete:'+t),button('恢復最近刪除','v8:undo')],
         [button('返回','v8:show:'+t)]])
    def edit_input(self,mode,p,raw):
        live=self.fetch_pack(p['name']);items=live['stickers'];parts=raw.split(maxsplit=1)
        if not parts or not parts[0].isdigit() or not 1<=int(parts[0])<=len(items):raise MediaError('請輸入有效的表情序號')
        i=int(parts[0])-1;st=items[i]
        if mode=='delete':
            if len(items)<=1:raise MediaError('至少保留一款表情')
            # The user selected Delete and explicitly entered the item index.
            self.s.telegram('deleteStickerFromSet',{'sticker':st['file_id']})
            REGISTRY.save_undo(self.uid,p['name'],st,i)
        elif mode=='reorder':
            if len(parts)!=2 or not parts[1].isdigit() or not 1<=int(parts[1])<=len(items):raise MediaError('輸入：原序號 新序號，例如 3 1')
            self.s.telegram('setStickerPositionInSet',{'sticker':st['file_id'],'position':int(parts[1])-1})
        elif mode=='emojiedit':
            if len(parts)!=2 or caption_emoji(parts[1])==['✨'] and '✨' not in parts[1]:raise MediaError('輸入：序號 Emoji，例如 2 😎')
            self.s.telegram('setStickerEmojiList',{'sticker':st['file_id'],'emoji_list':caption_emoji(parts[1])})
        clear(self.uid);return self.show(p)
    def undo(self):
        item=REGISTRY.undo(self.uid)
        if not item:raise MediaError('沒有可恢復的最近刪除紀錄')
        self.owns(item['name'])
        self.s.telegram('addStickerToSet',{'user_id':self.uid,'name':item['name'],'sticker':input_sticker(item['sticker'])})
        # A re-upload can get a new file_id. Find the re-added unique identifier.
        live=self.fetch_pack(item['name']);unique=item['sticker'].get('file_unique_id')
        match=next((x for x in live['stickers'] if unique and x.get('file_unique_id')==unique),None)
        REGISTRY.clear_undo(self.uid)
        if match:
            try:self.s.telegram('setStickerPositionInSet',{'sticker':match['file_id'],'position':min(item['position'],len(live['stickers'])-1)})
            except Exception:pass
        return self.send('最近刪除的表情已恢復。')
    def download(self,p):
        # Reuse the existing pack archive support, with its no-extra-cost limits.
        return self.s.legacy_native_message({'from':{'id':self.uid},'chat':{'id':self.chat,'type':'private'},'text':'/download '+p['name']})
    def mosaic(self,m,grid):
        w,h=map(int,grid.split('x'));im=load_image(self.s.native_file(m['file_id']))
        im=ImageOps.fit(im,(w*100,h*100),Image.Resampling.LANCZOS)
        self.send(f'正在製作 {w*h} 塊拼圖 Emoji…')
        stickers=[]
        for y in range(h):
            for x in range(w):
                tile=im.crop((x*100,y*100,(x+1)*100,(y+1)*100));b=io.BytesIO();tile.save(b,'PNG')
                stickers.append(convert_for_pack(self.s,self.uid,b.getvalue(),'custom_emoji'))
        active=REGISTRY.active(self.uid)
        if active and active['kind']!='custom_emoji':active=None
        return self.add_stickers(stickers,'custom_emoji',False,active,'我的拼圖 Emoji')
    def original(self,msg):
        st=msg.get('sticker')
        if not st:
            ids=[x['custom_emoji_id'] for x in msg.get('entities',[]) if x.get('type')=='custom_emoji' and x.get('custom_emoji_id')]
            if ids:
                items=self.s.telegram('getCustomEmojiStickers',{'custom_emoji_ids':ids[:1]})['result'];st=items[0] if items else None
        if not st:raise MediaError('請傳送一款 Telegram 貼圖或自訂 Emoji')
        ext='webm' if st.get('is_video') else 'tgs' if st.get('is_animated') else 'webp'
        blob=self.s.native_file(st['file_id']);self.s.native_document(self.chat,blob,'17-original.'+ext,{'webm':'video/webm','tgs':'application/gzip','webp':'image/webp'}[ext])
        clear(self.uid);return self.send('原始 Telegram 檔案已送出。')
    def tool_media(self,mode,m,msg):
        if mode=='original':return self.original(msg)
        if not m:raise MediaError('請傳送素材')
        self.send('正在轉換…')
        raw=self.s.native_file(m['file_id']);blob,name,mime=convert_media(raw,'png' if mode=='ai' else mode,'ai' if mode=='ai' else '')
        # Keep a short-lived HTTPS download in addition to the Telegram
        # document, so iOS users can save the exact transparent output bytes.
        rows=[]
        try:
            download=self.s.download_url(self.s.store_result(self.uid,blob,name,mime))
            rows.append([{'text':'下載／儲存原檔','url':download}])
        except Exception:pass
        try:result=self.s.native_document(self.chat,blob,name,mime)
        except Exception:
            if rows:
                clear(self.uid);return self.send('已產生檔案，但 Telegram 傳檔失敗。請使用下載連結儲存（30 分鐘有效）。',rows)
            raise
        clear(self.uid)
        doc=(result or {}).get('result',{}).get('document',{}) if isinstance(result,dict) else {}
        if mode=='ai' and doc.get('file_id'):
            token=secrets.token_hex(8)
            if len(PENDING)>=500:PENDING.pop(next(iter(PENDING)))
            PENDING[token]=(self.uid,doc['file_id'],time.monotonic()+900)
            rows.append([button('加入表情包','v8:addresult:'+token)])
            return self.send('去背完成。透明 PNG 已傳回聊天，亦可下載原檔（連結 30 分鐘有效）或加入目前表情包。',rows)
        return self.send('轉換完成。請儲存聊天中的檔案，或使用下載連結（30 分鐘有效）。',rows)

def callback(s,query):
    msg=query.get('message',{});chat=msg.get('chat',{});uid=query.get('from',{}).get('id')
    if not uid or chat.get('type')!='private' or chat.get('id')!=uid:return
    try:s.telegram('answerCallbackQuery',{'callback_query_id':query['id']})
    except Exception:pass
    w=Workflow(s,uid,chat['id']);p=str(query.get('data','')).split(':')
    try:
        if len(p)<2 or p[0]!='v8':return
        action=p[1];arg=p[2] if len(p)>2 else ''
        if action=='list':return w.list_packs(arg=='1',min(int(p[3]),25) if len(p)>3 and p[3].isdigit() else 0)
        if action=='new':return w.new_menu()
        if action=='newkind':
            if arg not in ('regular','custom_emoji','adaptive'):raise MediaError('不支援的表情種類')
            set_state(uid,'newkind',arg);s._chat_states.pop(uid,None)
            return w.send('請直接傳送第一個素材。工坊會建立新表情包；名稱稍後可改。')
        if action=='import':
            set_state(uid,'import');return w.send('請貼上本人透過拾柒工坊建立的 Telegram 表情包連結。')
        if action=='backup':return w.backup()
        if action=='restore':
            set_state(uid,'restore');return w.send('請傳送先前下載的 17-emoji-packs-backup.json 檔案。')
        if action=='tool':
            if arg not in ('emoji','sticker','ai','png','webp','gif','video_sticker','original') and arg not in STATIC_PRESETS:raise MediaError('工具不存在')
            set_state(uid,'tool',arg);s._chat_states.pop(uid,None)
            return w.send('請傳送要取得原檔的 Telegram 表情。' if arg=='original' else '請傳送靜態圖片。匯出後可手動匯入目標平台。' if arg in STATIC_PRESETS else '請傳送要處理的素材。')
        if action=='mosaic':
            set_state(uid,'mosaic_grid');return w.send('輸入拼圖尺寸，例如 2x2 或 3x3（最多9塊），再傳一張圖片。')
        if action=='undo':return w.undo()
        if action=='addresult':
            item=PENDING.get(arg)
            if not item or item[0]!=uid or item[2]<time.monotonic():raise MediaError('結果已過期，請重新傳送素材')
            result=w.add_media({'file_id':item[1]})
            PENDING.pop(arg,None);return result
        if action=='copyexternal':
            item=PENDING.get(arg)
            if not item or item[0]!=uid or item[2]<time.monotonic():raise MediaError('連結已過期，請重新貼上')
            name=item[1];live=s.telegram('getStickerSet',{'name':name})['result']
            if not 1<=len(live['stickers'])<=40:raise MediaError('每次最多複製40款')
            kind=live.get('sticker_type','custom_emoji')
            if kind not in ('regular','custom_emoji'):raise MediaError('只支援一般貼圖及自訂 Emoji')
            result=w.add_stickers([input_sticker(x) for x in live['stickers']],kind,False,None,(live['title']+' 副本')[:64])
            PENDING.pop(arg,None);return result
        row=w.get_row(arg)
        if action=='show':return w.show(row)
        if action=='select':
            if not REGISTRY.select(uid,row['name']):raise MediaError('請先恢復隱藏的包')
            clear(uid);s._chat_states.pop(uid,None);return w.send('已選擇：'+row['title']+'\n直接傳送素材，即可追加至此包。')
        if action=='rename':
            set_state(uid,'rename',row['name']);return w.send('請輸入新名稱（最多64字）。')
        if action=='copy':return w.copy(row)
        if action=='download':return w.download(row)
        if action in ('hide','unhide'):
            REGISTRY.hide(uid,row['name'],action=='hide')
            return w.list_packs(action=='unhide')
        if action=='edit':return w.edit(row)
        if action in ('delete','reorder','emojiedit'):
            set_state(uid,action,row['name'])
            instructions={'delete':'輸入要刪除的表情序號（例如 2）。送出後可用恢復功能復原。','reorder':'輸入原序號和新序號，例如 3 1。','emojiedit':'輸入序號和代表 Emoji，例如 2 😎。'}
            return w.send(instructions[action])
        raise MediaError('操作已失效，請重新開啟清單')
    except Exception as e:
        print('Telegram V8 callback failed '+type(e).__name__,flush=True)
        return w.send(str(e) if isinstance(e,MediaError) else '操作失敗，請稍後重試或重新讀取表情包。')

def handle(s,msg):
    """Return True when the V8 workflow consumed an update, else retain V7 behavior."""
    uid=msg['from']['id'];chat=msg['chat']['id'];w=Workflow(s,uid,chat)
    raw=(msg.get('text') or msg.get('caption') or '').strip()
    parts=raw.split(maxsplit=1);cmd=parts[0].split('@')[0].lower() if parts else '';arg=parts[1] if len(parts)>1 else ''
    mode,detail=state(uid);media=media_of(msg)
    selected=next((v for k,v in ROOT_MENU.items() if s.menu_key(k)==s.menu_key(raw)),None)
    if selected=='make':
        clear(uid);s._chat_states.pop(uid,None);active=REGISTRY.active(uid)
        w.send('直接傳送圖片、影片或 GIF。'+ ('\n目前追加至：'+active['title'] if active else '\n首次傳送會自動建立 Emoji 表情包。'),
           [[button('建立新包','v8:new'),button('選擇表情包','v8:list:0:0')]]);return True
    if selected=='packs' or (cmd=='/packs' and not arg) or s.menu_key(raw)==s.menu_key('📋 管理表情包'):
        clear(uid);s._chat_states.pop(uid,None);w.list_packs();return True
    if selected=='tools':w.tools();return True
    if selected=='studio':
        clear(uid);s._chat_states.pop(uid,None);w.send('進階動畫工坊：保留原有模板、文字與旋轉動畫。',[[{'text':'開啟工坊','web_app':{'url':s.STUDIO_URL}}]]);return True
    if cmd=='/cancel' or raw=='取消':
        clear(uid);s._chat_states.pop(uid,None);w.send('已取消目前操作；表情包仍保留。');return True
    if cmd=='/new' and (not arg or arg in ('adaptive','emoji','sticker')):
        if not arg:w.new_menu()
        else:
            set_state(uid,'newkind',{'adaptive':'adaptive','emoji':'custom_emoji','sticker':'regular'}[arg])
            w.send('直接傳送首個素材即可建立新表情包。')
        return True
    if cmd=='/backup':w.backup();return True
    if cmd=='/restore':
        set_state(uid,'restore');w.send('傳送表情包備份 JSON 檔。');return True
    if cmd in ('/original','/about'):
        set_state(uid,'tool','original');w.send('請傳送一款貼圖或自訂 Emoji，取得原始檔案。');return True
    if cmd=='/mosaic':
        if not arg:set_state(uid,'mosaic_grid');w.send('請輸入拼圖尺寸，例如 2x2 或 3x3（最多9塊）。')
        else:
            if not re.fullmatch(r'[1-3]x[1-3]',arg.lower()) or arg=='1x1':raise MediaError('請使用 2x2、3x2、3x3 等尺寸')
            set_state(uid,'mosaic',arg.lower());w.send('請傳送用來製作拼圖 Emoji 的圖片。')
        return True
    if cmd=='/undo':w.undo();return True
    # Preserve explicit old commands and old keyboard messages; clear V8 prompts
    # before entering the legacy workflow. This keeps V7 features intact.
    if cmd.startswith('/') or any(s.menu_key(raw)==s.menu_key(k) for k in s.MENU if k!='取消'):
        clear(uid);return False
    if mode=='import' and raw and not media:
        p=w.import_name(raw,select=True);clear(uid);w.show(p);return True
    if mode=='restore':
        if not media or not media.get('file_id'):raise MediaError('請傳送備份 JSON 檔')
        w.restore(s.native_file(media['file_id']));return True
    if mode=='rename' and raw and not media:
        w.owns(detail);p=REGISTRY.get(uid,detail)
        s.telegram('setStickerSetTitle',{'name':detail,'title':raw[:64]})
        REGISTRY.remember(uid,detail,raw[:64],p['kind'],p['adaptive'],False)
        clear(uid);w.show(REGISTRY.get(uid,detail));return True
    if mode in ('delete','reorder','emojiedit') and raw and not media:
        p=REGISTRY.get(uid,detail)
        if not p:raise MediaError('先重新讀取表情包')
        w.edit_input(mode,p,raw);return True
    if mode=='mosaic_grid' and raw:
        grid=raw.lower().replace('×','x').replace(' ','')
        if not re.fullmatch(r'[1-3]x[1-3]',grid) or grid=='1x1':raise MediaError('請使用 2x2、3x2、3x3 等尺寸')
        set_state(uid,'mosaic',grid);w.send('現在傳送圖片。');return True
    if mode=='mosaic' and media:w.mosaic(media,detail);return True
    if mode=='newkind' and media:w.add_media(media,raw,new_kind=detail);return True
    if mode=='tool' and (media or detail=='original'):
        w.tool_media(detail,media,msg);return True
    if mode:
        w.send('請完成目前步驟，或選「取消」。');return True
    if s.read_state(uid)[0]:return False
    if not media and raw.startswith(('https://t.me/addemoji/','https://t.me/addstickers/')):
        name=s.pack_name(raw)
        if s.owns_pack(uid,name,w.bot_name()):
            p=w.import_name(name,select=True);w.show(p);return True
        live=s.telegram('getStickerSet',{'name':name})['result']
        token=secrets.token_hex(8)
        if len(PENDING)>=500:PENDING.pop(next(iter(PENDING)))
        PENDING[token]=(uid,name,time.monotonic()+900)
        w.send(live['title']+' · '+str(len(live['stickers']))+' 款\n如你擁有素材授權，可建立獨立副本；原包不會被更改。',
         [[{'text':'開啟原包','url':link_for(name,live.get('sticker_type','custom_emoji'))}],[button('複製我有權使用的素材','v8:copyexternal:'+token)]])
        return True
    if media:
        w.add_media(media,raw);return True
    if msg.get('entities') and any(x.get('type')=='custom_emoji' for x in msg['entities']):
        w.original(msg);return True
    return False
