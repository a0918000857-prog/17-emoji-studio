import io, os, subprocess, tempfile, zipfile, pathlib, json, re, unicodedata, sys
import emoji_v8 as v8
from emoji_features import convert_media, MediaError, MAX_INPUT
from flask import Flask, request, send_file, jsonify
from PIL import Image
import imageio_ffmpeg
app=Flask(__name__)
app.config['MAX_CONTENT_LENGTH']=17*1024*1024
@app.get('/')
def home():
    return send_file(pathlib.Path(__file__).with_name('server-index.html'))
@app.get('/healthz')
def health():
    return 'ok'
@app.post('/api/export')
def export():
    try:
        files=request.files.getlist('frames')
        if not 30<=len(files)<=90: return jsonify(error='Invalid frame count'),400
        with tempfile.TemporaryDirectory() as d:
            p=pathlib.Path(d)
            for i,f in enumerate(files):
                im=Image.open(f.stream)
                if im.size!=(100,100): return jsonify(error='Invalid frame dimensions'),400
                im=im.convert('RGBA')
                if im.getchannel('A').getextrema()[0]!=0: return jsonify(error='Missing transparency'),400
                im.save(p/f'{i:03}.png')
            out=p/'emoji.webm'
            for crf in (24,32,40,48,55):
                subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-y','-loglevel','error','-framerate','30','-i',str(p/'%03d.png'),'-an','-c:v','libvpx-vp9','-pix_fmt','yuva420p','-auto-alt-ref','0','-b:v','0','-crf',str(crf),'-threads','2',str(out)],check=True,timeout=35)
                if out.stat().st_size<=256*1024: break
            if out.stat().st_size>256*1024: return jsonify(error='File exceeds Telegram size limit'),422
            return send_file(io.BytesIO(out.read_bytes()),mimetype='video/webm',as_attachment=True,download_name='17-emoji.webm')
    except Exception:
        return jsonify(error='Encoding failed; please retry'),500

import urllib.request, urllib.error, hmac
STUDIO_URL='https://one7-emoji-export.onrender.com/'
def telegram(method, data):
    token=os.environ.get('BOT_TOKEN','')
    req=urllib.request.Request('https://api.telegram.org/bot'+token+'/'+method,data=json.dumps(data).encode(),headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(req,timeout=12) as res:
            result=json.load(res)
            if not result.get('ok'): raise RuntimeError('Telegram rejected request')
            if method in ('sendMessage','sendDocument'):
                print('Telegram '+method+' accepted',flush=True)
            return result
    except urllib.error.HTTPError as e:
        # Log only the API method and HTTP status; no tokens, chat IDs or user text.
        print('Telegram '+method+' failed HTTP '+str(e.code),flush=True)
        raise RuntimeError('Telegram API error') from None
    except Exception as e:
        print('Telegram '+method+' failed '+type(e).__name__,flush=True)
        raise RuntimeError('Telegram connection error') from None

START_TEXT='拾柒表情工坊 V8.0.1\n直接傳送照片、影片或 GIF，即可製作並加入表情包。\n選擇「我的表情包」可切換目前追加的表情包。'
def main_keyboard():
    return v8.keyboard()

# Keep Telegram processing in the request. Reply via the Bot API webhook
# response itself, not a nested sendMessage network call. A threaded worker
# leaves the health endpoint available even while media processing blocks.
_seen={}
_job_lock=__import__('threading').Lock()
_user_locks=[__import__('threading').Lock() for _ in range(64)]

class WebhookTransport:
    def __init__(self):
        self.reply=None
        self.callback_ack=None
    def __getattr__(self,name):
        return getattr(sys.modules[__name__],name)
    def telegram(self,method,data):
        if method=='sendMessage':
            # Progress messages are superseded by the final reply for this update.
            self.reply={'method':'sendMessage',**data}
            return {'ok':True}
        if method=='answerCallbackQuery':
            # A single webhook response supports one method. Prioritize the
            # actionable chat reply; acknowledge directly only if no reply exists.
            self.callback_ack={'method':method,**data}
            return {'ok':True}
        return telegram(method,data)
    def response(self):
        payload=self.reply or self.callback_ack
        if payload:
            print('Telegram webhook response prepared '+payload['method'],flush=True)
            return jsonify(payload)
        return '',200

def process_message(msg,transport=None):
    chat=msg.get('chat',{})
    target=transport or sys.modules[__name__]
    try:
        native_message(msg,transport=transport)
        print('Telegram native message handled',flush=True)
    except Exception as e:
        print('Telegram native message failed '+type(e).__name__,flush=True)
        try:
            target.telegram('sendMessage',{'chat_id':chat['id'],'text':str(e) if isinstance(e,MediaError) else '處理失敗，請確認格式、權限或稍後重試。'})
        except Exception:
            print('Telegram error reply failed',flush=True)

def claim_update(update_id):
    with _job_lock:
        if update_id is not None and update_id in _seen:return False
        if update_id is not None:
            if len(_seen)>=2000:_seen.pop(next(iter(_seen)))
            _seen[update_id]=True
        return True

@app.post('/telegram/webhook')
def telegram_webhook():
    secret=os.environ.get('BOT_WEBHOOK_SECRET','')
    if not secret or not hmac.compare_digest(request.headers.get('X-Telegram-Bot-Api-Secret-Token',''),secret):
        return '',403
    data=request.get_json(silent=True) or {}
    callback=data.get('callback_query')
    transport=WebhookTransport()
    if callback:
        uid=callback.get('from',{}).get('id')
        if not isinstance(uid,int) or not claim_update(data.get('update_id')):return '',200
        with _user_locks[uid%len(_user_locks)]:
            try:
                v8.callback(transport,callback)
                print('Telegram V8 callback handled',flush=True)
            except Exception as e:print('Telegram V8 callback failed '+type(e).__name__,flush=True)
            return transport.response()
    msg=data.get('message') or {}
    chat=msg.get('chat',{})
    raw=msg.get('text') or ''
    cmd=raw.strip().split(maxsplit=1)[0].split('@')[0].lower() if raw.strip() else ''
    uid=msg.get('from',{}).get('id')
    if not chat.get('id') or not isinstance(uid,int):return '',200
    chat_type=chat.get('type')
    print('Telegram received '+('start' if cmd=='/start' else 'message')+' chat='+str(chat_type),flush=True)
    if chat_type!='private':
        if cmd=='/start':
            return jsonify(method='sendMessage',chat_id=chat['id'],text='請到本機器人的私人聊天視窗輸入 /start，使用拾柒表情工坊。')
        return '',200
    if chat['id']!=uid or not claim_update(data.get('update_id')):return '',200
    with _user_locks[uid%len(_user_locks)]:
        if cmd in ('/start','/help'):
            _chat_states.pop(uid,None)
            v8.clear(uid)
            transport.telegram('sendMessage',{'chat_id':chat['id'],'text':START_TEXT,'reply_markup':main_keyboard()})
        else:
            process_message(msg,transport)
        return transport.response()

@app.get('/telegram/setup')
def telegram_setup():
    secret=os.environ.get('BOT_WEBHOOK_SECRET','')
    if not secret or not os.environ.get('BOT_TOKEN'): return jsonify(error='Bot credentials not configured'),503
    if not hmac.compare_digest(request.headers.get('Authorization',''),'Bearer '+secret): return '',403
    try:
        telegram('setWebhook',{'url':STUDIO_URL+'telegram/webhook','secret_token':secret,'allowed_updates':['message','callback_query'],'max_connections':2})
        telegram('setMyCommands',{'commands':[{'command':'start','description':'開始製作'},{'command':'templates','description':'精品模板'},{'command':'help','description':'使用教學'},{'command':'studio','description':'進階工坊'},{'command':'new','description':'新建表情包'},{'command':'append','description':'追加表情'},{'command':'packs','description':'查看表情包'},{'command':'copy','description':'複製表情包'},{'command':'delete','description':'刪除表情'},{'command':'download','description':'整包下載'},{'command':'emoji','description':'動態表情轉換'},{'command':'sticker','description':'一般貼圖轉換'},{'command':'ai','description':'AI 圖片去背'},{'command':'rename','description':'重新命名表情包'},{'command':'cancel','description':'取消目前操作'},{'command':'mosaic','description':'拼圖 Emoji'},{'command':'original','description':'下載表情原始檔'},{'command':'backup','description':'備份我的表情包清單'},{'command':'restore','description':'恢復表情包清單'},{'command':'undo','description':'恢復最近刪除'}]})
        telegram('setChatMenuButton',{'menu_button':{'type':'web_app','text':'動態表情工坊','web_app':{'url':STUDIO_URL}}})
        return jsonify(ok=True)
    except Exception: return jsonify(error='Telegram setup failed'),502

# Register the webhook on worker startup, using credentials stored only in Render.
import threading, time
def register_bot():
    if not os.environ.get('BOT_TOKEN') or not os.environ.get('BOT_WEBHOOK_SECRET'): return
    for attempt in range(5):
        try:
            telegram('setWebhook',{'url':STUDIO_URL+'telegram/webhook','secret_token':os.environ['BOT_WEBHOOK_SECRET'],'allowed_updates':['message','callback_query'],'max_connections':2})
            telegram('setMyCommands',{'commands':[{'command':'start','description':'開始製作'},{'command':'templates','description':'精品模板'},{'command':'help','description':'使用教學'},{'command':'studio','description':'進階工坊'},{'command':'new','description':'新建表情包'},{'command':'append','description':'追加表情'},{'command':'packs','description':'查看表情包'},{'command':'copy','description':'複製表情包'},{'command':'delete','description':'刪除表情'},{'command':'download','description':'整包下載'},{'command':'emoji','description':'動態表情轉換'},{'command':'sticker','description':'一般貼圖轉換'},{'command':'ai','description':'AI 圖片去背'},{'command':'rename','description':'重新命名表情包'},{'command':'cancel','description':'取消目前操作'},{'command':'mosaic','description':'拼圖 Emoji'},{'command':'original','description':'下載表情原始檔'},{'command':'backup','description':'備份我的表情包清單'},{'command':'restore','description':'恢復表情包清單'},{'command':'undo','description':'恢復最近刪除'}]})
            telegram('setChatMenuButton',{'menu_button':{'type':'web_app','text':'動態表情工坊','web_app':{'url':STUDIO_URL}}})
            print('Telegram bot registration successful',flush=True)
            try:
                identity=telegram('getMe',{})['result'].get('username','')
                if re.fullmatch(r'[A-Za-z0-9_]+',identity): print('Telegram bot username @'+identity,flush=True)
                info=telegram('getWebhookInfo',{})['result']
                print('Telegram webhook pending='+str(info.get('pending_update_count',0))+' last_error_present='+str(bool(info.get('last_error_message'))),flush=True)
            except Exception: print('Telegram registration status diagnostics unavailable',flush=True)
            return
        except Exception:
            print('Telegram registration retry',flush=True)
            time.sleep(5)


import hashlib, secrets, urllib.parse
def verified_user(raw):
    pairs=dict(urllib.parse.parse_qsl(raw,keep_blank_values=True))
    supplied=pairs.pop('hash','')
    key=hmac.new(b'WebAppData',os.environ['BOT_TOKEN'].encode(),hashlib.sha256).digest()
    check='\n'.join(k+'='+v for k,v in sorted(pairs.items()))
    if not hmac.compare_digest(supplied,hmac.new(key,check.encode(),hashlib.sha256).hexdigest()): raise ValueError('Invalid session')
    age=time.time()-int(pairs['auth_date'])
    if age< -60 or age>3600: raise ValueError('Expired session')
    return int(json.loads(pairs['user'])['id'])
def upload_sticker(uid,blob,kind='video'):
    if kind not in ('video','static','animated'):raise ValueError('Invalid sticker format')
    ext,mime={'video':('webm','video/webm'),'static':('webp','image/webp'),'animated':('tgs','application/gzip')}[kind]
    boundary=secrets.token_hex(24)
    chunks=[]
    for k,v in {'user_id':str(uid),'sticker_format':kind}.items():
        chunks.append(('--'+boundary+'\r\nContent-Disposition: form-data; name="'+k+'"\r\n\r\n'+v+'\r\n').encode())
    chunks.append(('--'+boundary+'\r\nContent-Disposition: form-data; name="sticker"; filename="emoji.'+ext+'"\r\nContent-Type: '+mime+'\r\n\r\n').encode()+blob+b'\r\n')
    chunks.append(('--'+boundary+'--\r\n').encode())
    req=urllib.request.Request('https://api.telegram.org/bot'+os.environ['BOT_TOKEN']+'/uploadStickerFile',data=b''.join(chunks),headers={'Content-Type':'multipart/form-data; boundary='+boundary})
    with urllib.request.urlopen(req,timeout=20) as res: return json.load(res)['result']['file_id']
def upload_emoji(uid,blob):return upload_sticker(uid,blob,'video')

@app.post('/api/emoji-pack')
def create_emoji_pack():
    try: uid=verified_user(request.form.get('initData',''))
    except Exception: return jsonify(error='請從 Telegram 機器人重新開啟工坊'),401
    files=request.files.getlist('stickers')
    if not 1<=len(files)<=12: return jsonify(error='每次可建立 1 至 12 款表情'),400
    title=request.form.get('title','我的專屬表情').strip()[:64] or '我的專屬表情'
    blobs=[f.read(262145) for f in files]
    if any(not b.startswith(b'\x1a\x45\xdf\xa3') or len(b)>262144 for b in blobs): return jsonify(error='表情檔案格式或大小不符'),400
    try:
        username=telegram('getMe',{})['result']['username']
        name=new_pack_name(uid,username)
        stickers=[{'sticker':upload_emoji(uid,b),'format':'video','emoji_list':['✨']} for b in blobs]
        result=telegram('createNewStickerSet',{'user_id':uid,'name':name,'title':title,'stickers':stickers,'sticker_type':'custom_emoji'})
        if not result.get('ok'): raise ValueError('Telegram rejected pack')
        v8.REGISTRY.remember(uid,name,title,'custom_emoji',False,select=True)
        url='https://t.me/addemoji/'+name
        try: telegram('sendMessage',{'chat_id':uid,'text':'你的專屬表情包已建立！點擊下方連結加入使用。','reply_markup':{'inline_keyboard':[[{'text':'加入我的表情包','url':url}]]}})
        except Exception: pass
        return jsonify(url=url,name=name,title=title)
    except Exception: return jsonify(error='Telegram 未能建立表情包，請稍後再試或下載檔案手動上傳。'),502

@app.post('/api/v8/packs')
def v8_packs():
    data=request.get_json(silent=True) or {}
    try:uid=verified_user(data.get('initData',''))
    except Exception:return jsonify(error='請從 Telegram 開啟工坊'),401
    try:
        action=data.get('action','list')
        if action=='select':
            name=pack_name(data.get('name',''))
            if not v8.REGISTRY.select(uid,name):return jsonify(error='請先匯入此表情包'),404
        elif action=='import':
            w=v8.Workflow(sys.modules[__name__],uid,uid);w.import_name(data.get('name',''),select=True)
        elif action!='list':return jsonify(error='不支援的操作'),400
        active=v8.REGISTRY.active(uid)
        return jsonify(packs=v8.REGISTRY.list(uid),active=active['name'] if active else None)
    except Exception:return jsonify(error='無法讀取表情包清單'),422

@app.post('/api/quick-convert')
def quick_convert():
    f=request.files.get('media')
    if not f: return jsonify(error='請選擇檔案'),400
    try:
        blob,name,mime=convert_media(f.read(MAX_INPUT+1),request.form.get('kind','emoji'),request.form.get('background',''))
        return send_file(io.BytesIO(blob),mimetype=mime,as_attachment=True,download_name=name)
    except MediaError as e: return jsonify(error=str(e)),422
    except Exception: return jsonify(error='無法轉換此檔案'),422

# Manage only packs created by this bot for the authenticated owner.
# Owner ID is embedded in new pack names; legacy packs remain read-only.
@app.post('/api/pack-manage')
def pack_manage():
    data=request.get_json(silent=True) or {}
    try: uid=verified_user(data.get('initData',''))
    except Exception: return jsonify(error='請從 Telegram 重新開啟'),401
    try:
        name=pack_name(str(data.get('name','')))
        username=telegram('getMe',{})['result']['username']
        owned=name.startswith('e17_'+str(uid)+'_') and name.endswith('_by_'+username)
        action=data.get('action','view')
        if action!='view' and not owned: return jsonify(error='只能修改自己在新版工坊建立的表情包'),403
        if action=='rename':
            title=str(data.get('title','')).strip()[:64]
            if not title: return jsonify(error='請輸入名稱'),400
            telegram('setStickerSetTitle',{'name':name,'title':title})
        elif action=='delete':
            pack=telegram('getStickerSet',{'name':name})['result']
            fid=data.get('file_id')
            if len(pack['stickers'])<=1 or not any(x['file_id']==fid for x in pack['stickers']): return jsonify(error='至少保留一款表情'),400
            telegram('deleteStickerFromSet',{'sticker':fid})
        elif action=='copy':
            source=telegram('getStickerSet',{'name':name})['result']
            new=copy_pack(uid,source,username)
            v8.REGISTRY.remember(uid,new,(source['title']+' 副本')[:64],source.get('sticker_type','custom_emoji'),False,select=True)
            return jsonify(name=new,title=source['title']+' 副本',url=v8.link_for(new,source.get('sticker_type','custom_emoji')))
        elif action!='view': return jsonify(error='不支援的操作'),400
        pack=telegram('getStickerSet',{'name':name})['result']
        if owned:v8.REGISTRY.remember(uid,name,pack['title'],pack.get('sticker_type','custom_emoji'),any(x.get('needs_repainting') for x in pack['stickers']))
        return jsonify(name=name,title=pack['title'],owned=owned,stickers=[{'file_id':x['file_id'],'emoji':x.get('emoji','✨')} for x in pack['stickers']])
    except Exception: return jsonify(error='無法讀取或修改表情包'),422

@app.post('/api/pack-append')
def pack_append():
    try: uid=verified_user(request.form.get('initData',''))
    except Exception: return jsonify(error='請從 Telegram 重新開啟'),401
    try: name=pack_name(request.form.get('name',''))
    except ValueError: return jsonify(error='表情包連結無效'),400
    f=request.files.get('sticker')
    if not f: return jsonify(error='請選擇 WEBM 表情'),400
    blob=f.read(262145)
    if len(blob)>262144 or not blob.startswith(bytes.fromhex('1a45dfa3')): return jsonify(error='需要 256KB 以內的 WEBM'),400
    try:
        username=telegram('getMe',{})['result']['username']
        if not name.startswith('e17_'+str(uid)+'_') or not name.endswith('_by_'+username): return jsonify(error='只能追加至本人新版表情包'),403
        pack=telegram('getStickerSet',{'name':name})['result']
        if pack.get('sticker_type')!='custom_emoji': return jsonify(error='需要自訂表情包'),400
        result=telegram('addStickerToSet',{'user_id':uid,'name':name,'sticker':{'sticker':upload_emoji(uid,blob),'format':'video','emoji_list':['✨']}})
        if not result.get('ok'): raise ValueError()
        return jsonify(ok=True)
    except Exception: return jsonify(error='Telegram 未能追加表情'),422
@app.post('/api/pack-download')
def pack_download():
    data=request.get_json(silent=True) or {}
    try: uid=verified_user(data.get('initData',''))
    except Exception: return jsonify(error='請從 Telegram 重新開啟'),401
    try:
        name=pack_name(str(data.get('name','')))
        username=telegram('getMe',{})['result']['username']
        if not name.startswith('e17_'+str(uid)+'_') or not name.endswith('_by_'+username): return jsonify(error='僅支援下載本人新版表情包'),403
        pack=telegram('getStickerSet',{'name':name})['result']
        if len(pack['stickers'])>40: return jsonify(error='目前最多下載40款'),400
        out=io.BytesIO()
        with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:
            for i,st in enumerate(pack['stickers']):
                path=telegram('getFile',{'file_id':st['file_id']})['result']['file_path']
                with urllib.request.urlopen('https://api.telegram.org/file/bot'+os.environ['BOT_TOKEN']+'/'+path,timeout=8) as res:
                    blob=res.read(524289)
                if len(blob)>524288: raise ValueError()
                ext='webm' if st.get('is_video') else 'tgs' if st.get('is_animated') else 'webp'
                z.writestr(str(i+1).zfill(3)+'.'+ext,blob)
        out.seek(0)
        return send_file(out,mimetype='application/zip',as_attachment=True,download_name='17-pack.zip')
    except Exception: return jsonify(error='整包下載失敗'),422

# Native Telegram interaction. The advanced animation studio remains a separate Mini App.
def pack_name(value):
    value=value.strip().rstrip('/').split('/')[-1].split('?')[0]
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}',value): raise ValueError('Invalid pack name')
    return value

def new_pack_name(uid,bot):
    prefix='e17_'+str(uid)+'_'
    suffix='_by_'+bot
    length=min(12,64-len(prefix)-len(suffix))
    if length<6: raise ValueError('Bot username too long')
    return prefix+secrets.token_hex(6)[:length]+suffix

def owns_pack(uid,name,bot):
    return name.lower().startswith('e17_'+str(uid)+'_') and name.lower().endswith('_by_'+bot.lower())

def copy_pack(uid,source,bot):
    items=source['stickers']
    if not 1<=len(items)<=40: raise MediaError('目前每次最多複製40款')
    new=new_pack_name(uid,bot)
    stickers=[{'sticker':x['file_id'],'format':'video' if x.get('is_video') else 'animated' if x.get('is_animated') else 'static','emoji_list':[x.get('emoji') or '✨']} for x in items]
    telegram('createNewStickerSet',{'user_id':uid,'name':new,'title':(source['title']+' 副本')[:64],'stickers':stickers,'sticker_type':source.get('sticker_type','custom_emoji')})
    return new

MENU={
    '✨ 動態表情':'emoji','🖼 一般貼圖':'sticker','✂️ AI 圖片去背':'ai',
    '📦 建立表情包':'new','➕ 追加表情':'append','📋 管理表情包':'packs',
    '📁 複製表情包':'copy','⬇️ 整包下載':'download','🎨 進階動畫工坊':'studio',
    '取消':'cancel'
}
def menu_key(text):
    return ' '.join(unicodedata.normalize('NFKC',text).replace('\ufe0f','').split())
_NORMAL_MENU={menu_key(k):v for k,v in MENU.items()}
_chat_states={}
_recent_packs={}
def store_state(uid, mode, detail=''):
    if len(_chat_states)>=500 and uid not in _chat_states:
        _chat_states.pop(next(iter(_chat_states)))
    _chat_states[uid]=(mode,detail,time.monotonic()+900)
def read_state(uid):
    state=_chat_states.get(uid)
    if state and state[2]>time.monotonic(): return state[:2]
    _chat_states.pop(uid,None)
    return ('','')
def remember_pack(uid,name):
    if len(_recent_packs)>=500 and uid not in _recent_packs: _recent_packs.pop(next(iter(_recent_packs)))
    items=_recent_packs.setdefault(uid,[])
    if name in items: items.remove(name)
    items.insert(0,name)
    del items[10:]

def legacy_native_message(msg,transport=None):
    telegram=transport.telegram if transport else globals()['telegram']
    uid=msg['from']['id']; chat=msg['chat']['id']
    raw=msg.get('text') or msg.get('caption') or ''
    selected=_NORMAL_MENU.get(menu_key(raw))
    parts=raw.strip().split(maxsplit=1)
    cmd=parts[0].split('@')[0].lower() if parts else ''
    arg=parts[1].strip() if len(parts)>1 else ''
    def reply(body,studio=False):
        keyboard=[[{'text':a},{'text':b}] for a,b in (
            ('✨ 動態表情','🖼 一般貼圖'),('✂️ AI 圖片去背','📦 建立表情包'),
            ('➕ 追加表情','📋 管理表情包'),('📁 複製表情包','⬇️ 整包下載'),
            ('🎨 進階動畫工坊','取消'))]
        markup={'inline_keyboard':[[{'text':'開啟進階動畫工坊','web_app':{'url':STUDIO_URL}}]]} if studio else main_keyboard()
        return telegram('sendMessage',{'chat_id':chat,'text':body,'reply_markup':markup})
    def bot_name(): return telegram('getMe',{})['result']['username']
    def owned(name):
        if not owns_pack(uid,name,bot_name()): raise MediaError('僅能修改本人透過此工坊建立的表情包')
    def media_of(m):
        media=next((m[k] for k in ('animation','video','document','sticker') if m.get(k)),None)
        if not media and m.get('photo'): media=m['photo'][-1]
        return media
    def fetch_media(media):
        if media.get('file_size',0)>MAX_INPUT: raise MediaError('檔案不可超過16 MB')
        return native_file(media['file_id'])
    def perform_pack(mode,name,extra=''):
        name=pack_name(name)
        if mode!='packs': owned(name)
        pack=telegram('getStickerSet',{'name':name})['result']
        items=pack['stickers']
        if mode=='packs':
            return reply(pack['title']+' · '+str(len(items))+' 款\nhttps://t.me/addemoji/'+name+'\n重新命名：/rename '+name+' 新名稱\n刪除指定表情：/delete '+name+' 序號')
        if mode=='rename':
            if not extra.strip(): raise MediaError('請輸入新名稱')
            telegram('setStickerSetTitle',{'name':name,'title':extra[:64]})
            return reply('表情包已重新命名')
        if mode=='delete':
            if not extra.isdigit() or not 1<=int(extra)<=len(items) or len(items)<=1: raise MediaError('請指定有效序號，且至少保留一款')
            telegram('deleteStickerFromSet',{'sticker':items[int(extra)-1]['file_id']})
            return reply('指定表情已刪除')
        if mode=='copy':
            new=copy_pack(uid,pack,bot_name()); remember_pack(uid,new)
            return reply('複製完成：https://t.me/addemoji/'+new)
        if len(items)>40: raise MediaError('目前最多下載40款')
        out=io.BytesIO()
        with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:
            for i,x in enumerate(items):
                ext='webm' if x.get('is_video') else 'tgs' if x.get('is_animated') else 'webp'
                z.writestr(f'{i+1:03}.{ext}',native_file(x['file_id']))
                if out.tell()>20*1024*1024: raise MediaError('整包超過20 MB')
        return native_document(chat,out.getvalue(),'17-pack.zip','application/zip')
    if cmd in ('/start','/help','/templates','/studio') or selected=='studio':
        _chat_states.pop(uid,None)
        if cmd in ('/studio','/templates') or selected=='studio':
            return reply('完整模板、文字、配色及動畫調整都在進階工坊。',True)
        return reply('拾柒表情工坊 V7\n直接傳送照片、影片、GIF 或貼圖即可轉為動態表情。\n也可使用下方選單建立／追加／管理表情包。\n使用 /new 名稱、/append 連結 回覆素材可快速操作。')
    if cmd=='/cancel' or selected=='cancel':
        _chat_states.pop(uid,None); return reply('已取消目前操作。')
    action=selected or (cmd[1:] if cmd.startswith('/') else '')
    if selected: arg=''
    mode,detail=read_state(uid)
    media=media_of(msg) or (media_of(msg.get('reply_to_message',{})) if action else None)
    if action in ('emoji','sticker','ai','png','webp','gif','video_sticker'):
        mode=action; detail=''
        if not media:
            store_state(uid,mode)
            return reply('請傳送要處理的素材。去背模式僅接受圖片。')
    elif action in ('new','append'):
        mode=action; detail=arg
        if not detail:
            store_state(uid,mode+'_input')
            return reply('請輸入新表情包名稱。' if mode=='new' else '請貼上本人表情包連結。')
        if not media:
            if mode=='append': owned(pack_name(detail))
            store_state(uid,mode,detail); return reply('請傳送要加入的素材。')
    elif action in ('packs','copy','download','rename','delete'):
        if arg:
            a=arg.split(maxsplit=1)
            _chat_states.pop(uid,None)
            return perform_pack(action,a[0],a[1] if len(a)>1 else '')
        store_state(uid,action+'_input')
        recent=_recent_packs.get(uid,[])
        return reply('請貼上表情包連結。'+ ('\n近期表情包：\n'+'\n'.join('https://t.me/addemoji/'+n for n in recent) if recent else ''))
    elif action:
        return reply('不支援此指令，請使用下方選單。')
    elif mode.endswith('_input') and raw and not media:
        mode=mode[:-6]
        if mode in ('new','append'):
            if mode=='append': owned(pack_name(raw))
            store_state(uid,mode,raw[:200]); return reply('請傳送要加入的素材。')
        _chat_states.pop(uid,None)
        a=raw.split(maxsplit=1); return perform_pack(mode,a[0],a[1] if len(a)>1 else '')
    elif not media:
        if raw.startswith(('https://t.me/addemoji/','https://t.me/addstickers/')):
            return perform_pack('packs',raw)
        return reply('請選擇功能，或直接傳送素材。')
    if not media or mode.endswith('_input'): return reply('請先輸入名稱或連結。')
    mode=mode or 'emoji'
    if mode=='append': owned(pack_name(detail))
    # Once a media step succeeds, clear the session; the pack link remains usable.
    reply('正在處理素材…')
    source=fetch_media(media)
    if mode in ('new','append'):
        blob,_,_=convert_media(source,'emoji')
        st={'sticker':upload_emoji(uid,blob),'format':'video','emoji_list':['✨']}
        if mode=='new':
            name=new_pack_name(uid,bot_name())
            telegram('createNewStickerSet',{'user_id':uid,'name':name,'title':detail[:64],'stickers':[st],'sticker_type':'custom_emoji'})
        else:
            name=pack_name(detail)
            telegram('addStickerToSet',{'user_id':uid,'name':name,'sticker':st})
        remember_pack(uid,name); _chat_states.pop(uid,None)
        if mode=='new':v8.REGISTRY.remember(uid,name,detail[:64],'custom_emoji',False,select=True)
        else:
            try:
                p=telegram('getStickerSet',{'name':name})['result'];v8.REGISTRY.remember(uid,name,p['title'],p.get('sticker_type','custom_emoji'),False,select=True)
            except Exception:pass
        return reply('已完成：https://t.me/addemoji/'+name)
    blob,filename,mime=convert_media(source,'png' if mode=='ai' else mode,'ai' if mode=='ai' else '')
    native_document(chat,blob,filename,mime); _chat_states.pop(uid,None)
    return reply('處理完成。可下載成品，或回覆原素材使用 /new 名稱 建立表情包。')

def native_message(msg,transport=None):
    if not v8.handle(transport or sys.modules[__name__],msg):return legacy_native_message(msg,transport=transport)

def native_file(fid):
    path=telegram('getFile',{'file_id':fid})['result']['file_path']
    with urllib.request.urlopen('https://api.telegram.org/file/bot'+os.environ['BOT_TOKEN']+'/'+path,timeout=15) as res:
        blob=res.read(16*1024*1024+1)
    if len(blob)>16*1024*1024: raise ValueError('File too large')
    return blob

def native_document(chat,blob,filename,mime):
    boundary=secrets.token_hex(24)
    body=('--'+boundary+'\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n'+str(chat)+'\r\n--'+boundary+'\r\nContent-Disposition: form-data; name="document"; filename="'+filename+'"\r\nContent-Type: '+mime+'\r\n\r\n').encode()+blob+('\r\n--'+boundary+'--\r\n').encode()
    req=urllib.request.Request('https://api.telegram.org/bot'+os.environ['BOT_TOKEN']+'/sendDocument',data=body,headers={'Content-Type':'multipart/form-data; boundary='+boundary})
    try:
        with urllib.request.urlopen(req,timeout=20) as res:
            result=json.load(res)
            if not result.get('ok'): raise RuntimeError('Telegram rejected document')
            print('Telegram sendDocument accepted',flush=True)
            return result
    except urllib.error.HTTPError as e:
        print('Telegram sendDocument failed HTTP '+str(e.code),flush=True)
        raise RuntimeError('Telegram rejected document') from None
    except Exception as e:
        print('Telegram sendDocument failed '+type(e).__name__,flush=True)
        raise RuntimeError('Telegram document delivery failed') from None

threading.Thread(target=register_bot,daemon=True).start()
