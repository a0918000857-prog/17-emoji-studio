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
