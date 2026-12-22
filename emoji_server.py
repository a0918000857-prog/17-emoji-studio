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
