import io, os, subprocess, tempfile, zipfile, pathlib, json
from flask import Flask, request, send_file, jsonify
from PIL import Image
import imageio_ffmpeg
app=Flask(__name__)
app.config['MAX_CONTENT_LENGTH']=16*1024*1024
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

import urllib.request, hmac
STUDIO_URL='https://one7-emoji-export.onrender.com/'
def telegram(method, data):
    token=os.environ.get('BOT_TOKEN','')
    req=urllib.request.Request('https://api.telegram.org/bot'+token+'/'+method,data=json.dumps(data).encode(),headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=12) as res:
        return json.load(res)
@app.post('/telegram/webhook')
def telegram_webhook():
    secret=os.environ.get('BOT_WEBHOOK_SECRET','')
    if not secret or not hmac.compare_digest(request.headers.get('X-Telegram-Bot-Api-Secret-Token',''),secret):
        return '',403
    msg=(request.get_json(silent=True) or {}).get('message',{})
    chat=msg.get('chat',{})
    if chat.get('type')!='private': return '',200
    cmd=msg.get('text','').split(' ')[0].split('@')[0]
    if cmd not in ('/start','/help','/templates'): return '',200
    body='拾柒動態表情工坊｜17 EMOJI STUDIO\n\n打造你的專屬動態表情。\n精品模板・自訂文字・透明背景\n\n點擊下方按鈕開始製作。'
    if cmd=='/help': body='使用教學\n1. 開啟工坊\n2. 選擇模板及輸入文字\n3. 調整配色與動畫\n4. 匯出 WEBM 並使用 @Stickers 上傳自訂表情。'
    if cmd=='/templates': body='開啟工坊後，點選模板庫即可瀏覽精品模板。'
    try:
        telegram('sendMessage',{'chat_id':chat['id'],'text':body,'reply_markup':{'inline_keyboard':[[{'text':'立即開始製作','web_app':{'url':STUDIO_URL}}]]}})
    except Exception:
        return '',502
    return '',200
@app.get('/telegram/setup')
def telegram_setup():
    secret=os.environ.get('BOT_WEBHOOK_SECRET','')
    if not secret or not os.environ.get('BOT_TOKEN'): return jsonify(error='Bot credentials not configured'),503
    if not hmac.compare_digest(request.headers.get('Authorization',''),'Bearer '+secret): return '',403
    try:
        telegram('setWebhook',{'url':STUDIO_URL+'telegram/webhook','secret_token':secret,'allowed_updates':['message']})
        telegram('setMyCommands',{'commands':[{'command':'start','description':'開始製作'},{'command':'templates','description':'精品模板'},{'command':'help','description':'使用教學'}]})
        telegram('setChatMenuButton',{'menu_button':{'type':'web_app','text':'動態表情工坊','web_app':{'url':STUDIO_URL}}})
        return jsonify(ok=True)
    except Exception: return jsonify(error='Telegram setup failed'),502

# Register the webhook on worker startup, using credentials stored only in Render.
import threading, time
def register_bot():
    if not os.environ.get('BOT_TOKEN') or not os.environ.get('BOT_WEBHOOK_SECRET'): return
    for attempt in range(5):
        try:
            telegram('setWebhook',{'url':STUDIO_URL+'telegram/webhook','secret_token':os.environ['BOT_WEBHOOK_SECRET'],'allowed_updates':['message']})
            telegram('setMyCommands',{'commands':[{'command':'start','description':'開始製作'},{'command':'templates','description':'精品模板'},{'command':'help','description':'使用教學'}]})
            telegram('setChatMenuButton',{'menu_button':{'type':'web_app','text':'動態表情工坊','web_app':{'url':STUDIO_URL}}})
            print('Telegram bot registration successful',flush=True)
            return
        except Exception:
            print('Telegram registration retry',flush=True)
            time.sleep(5)
threading.Thread(target=register_bot,daemon=True).start()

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
def upload_emoji(uid,blob):
    boundary=secrets.token_hex(24)
    chunks=[]
    for k,v in {'user_id':str(uid),'sticker_format':'video'}.items():
        chunks.append(('--'+boundary+'\r\nContent-Disposition: form-data; name="'+k+'"\r\n\r\n'+v+'\r\n').encode())
    chunks.append(('--'+boundary+'\r\nContent-Disposition: form-data; name="sticker"; filename="emoji.webm"\r\nContent-Type: video/webm\r\n\r\n').encode()+blob+b'\r\n')
    chunks.append(('--'+boundary+'--\r\n').encode())
    req=urllib.request.Request('https://api.telegram.org/bot'+os.environ['BOT_TOKEN']+'/uploadStickerFile',data=b''.join(chunks),headers={'Content-Type':'multipart/form-data; boundary='+boundary})
    with urllib.request.urlopen(req,timeout=20) as res: return json.load(res)['result']['file_id']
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
        name='e17_'+str(uid)+'_'+secrets.token_hex(6)+'_by_'+username
        stickers=[{'sticker':upload_emoji(uid,b),'format':'video','emoji_list':['✨']} for b in blobs]
        result=telegram('createNewStickerSet',{'user_id':uid,'name':name,'title':title,'stickers':stickers,'sticker_type':'custom_emoji'})
        if not result.get('ok'): raise ValueError('Telegram rejected pack')
        url='https://t.me/addemoji/'+name
        try: telegram('sendMessage',{'chat_id':uid,'text':'你的專屬表情包已建立！點擊下方連結加入使用。','reply_markup':{'inline_keyboard':[[{'text':'加入我的表情包','url':url}]]}})
        except Exception: pass
        return jsonify(url=url,name=name,title=title)
    except Exception: return jsonify(error='Telegram 未能建立表情包，請稍後再試或下載檔案手動上傳。'),502

@app.post('/api/quick-convert')
def quick_convert():
    f=request.files.get('media')
    if not f: return jsonify(error='請選擇檔案'),400
    try:
        with tempfile.TemporaryDirectory() as d:
            p=pathlib.Path(d); src=p/'input'; f.save(src)
            kind=request.form.get('kind','emoji')
            if kind=='sticker':
                im=Image.open(src).convert('RGBA')
                im.thumbnail((512,512),Image.Resampling.LANCZOS)
                if max(im.size)<512:
                    scale=512/max(im.size); im=im.resize(tuple(round(v*scale) for v in im.size),Image.Resampling.LANCZOS)
                out=io.BytesIO(); im.save(out,format='WEBP',quality=85); out.seek(0)
                return send_file(out,mimetype='image/webp',as_attachment=True,download_name='17-sticker.webp')
            out=p/'emoji.webm'
            subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-y','-loglevel','error','-i',str(src),'-t','3','-vf','fps=30,scale=100:100:force_original_aspect_ratio=decrease,format=rgba,pad=100:100:(ow-iw)/2:(oh-ih)/2:color=black@0','-an','-c:v','libvpx-vp9','-pix_fmt','yuva420p','-auto-alt-ref','0','-b:v','0','-crf','40','-threads','2',str(out)],check=True,timeout=30)
            if out.stat().st_size>262144: return jsonify(error='影片過大，請縮短影片'),422
            return send_file(io.BytesIO(out.read_bytes()),mimetype='video/webm',as_attachment=True,download_name='17-emoji.webm')
    except Exception: return jsonify(error='無法轉換此檔案'),422

# Manage only packs created by this bot for the authenticated owner.
# Owner ID is embedded in new pack names; legacy packs remain read-only.
@app.post('/api/pack-manage')
def pack_manage():
    data=request.get_json(silent=True) or {}
    try: uid=verified_user(data.get('initData',''))
    except Exception: return jsonify(error='請從 Telegram 重新開啟'),401
    name=str(data.get('name','')).strip().split('/')[-1]
    try:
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
        elif action!='view': return jsonify(error='不支援的操作'),400
        pack=telegram('getStickerSet',{'name':name})['result']
        return jsonify(name=name,title=pack['title'],owned=owned,stickers=[{'file_id':x['file_id'],'emoji':x.get('emoji','✨')} for x in pack['stickers']])
    except Exception: return jsonify(error='無法讀取或修改表情包'),422

@app.post('/api/pack-append')
def pack_append():
    try: uid=verified_user(request.form.get('initData',''))
    except Exception: return jsonify(error='請從 Telegram 重新開啟'),401
    name=request.form.get('name','').strip().rstrip('/').split('/')[-1]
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
    name=str(data.get('name','')).strip().rstrip('/').split('/')[-1]
    try:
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
