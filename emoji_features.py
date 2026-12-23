"""Bounded local media conversion for the Telegram and Mini App interfaces."""
import collections
import io
import os
import pathlib
import subprocess
import tempfile
import sys
from bounded_http import fetch as bounded_fetch

from PIL import Image, ImageOps, ImageChops, UnidentifiedImageError
import imageio_ffmpeg

MAX_INPUT = 16 * 1024 * 1024
MAX_VIDEO = 256 * 1024
MAX_IMAGE = 512 * 1024
Image.MAX_IMAGE_PIXELS = 12_000_000


class MediaError(ValueError):
    pass


def load_image(blob):
    try:
        im = Image.open(io.BytesIO(blob))
        if im.width * im.height > Image.MAX_IMAGE_PIXELS:
            raise MediaError('圖片解析度過高')
        return ImageOps.exif_transpose(im).convert('RGBA')
    except (OSError, Image.DecompressionBombError) as e:
        raise MediaError('請提供有效圖片') from e


def fit_square(im, size):
    scale = min(size / im.width, size / im.height)
    im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))),
                   Image.Resampling.LANCZOS)
    out = Image.new('RGBA', (size, size))
    out.alpha_composite(im, ((size-im.width)//2, (size-im.height)//2))
    return out


def remove_background(blob):
    """Remove edge-connected near-uniform backgrounds. Not an AI segmentation model."""
    im = load_image(blob)
    if im.width * im.height > 4_000_000:
        im.thumbnail((2000, 2000), Image.Resampling.LANCZOS)
    w, h = im.size
    # Analyse reduced image to keep memory and runtime bounded.
    sample = im.copy()
    sample.thumbnail((384,384), Image.Resampling.LANCZOS)
    sw,sh=sample.size
    pixels=list(sample.getdata())
    corners=[pixels[0],pixels[sw-1],pixels[(sh-1)*sw],pixels[-1]]
    # Refuse uncertain scenes instead of silently deleting the subject.
    def distance(a,b): return max(abs(a[i]-b[i]) for i in range(3))
    references=[c for c in corners if c[3]>30]
    if len(references)<2: return im
    base=max(references,key=lambda c:sum(distance(c,x)<36 for x in references))
    if sum(distance(base,x)<36 for x in references)<3:
        raise MediaError('背景顏色不一致，無法可靠自動去背；請先使用透明素材')
    visited=bytearray(sw*sh)
    q=collections.deque()
    def visit(i):
        if not visited[i] and (pixels[i][3]<20 or distance(pixels[i],base)<40):
            visited[i]=1
            q.append(i)
    for x in range(sw): visit(x); visit((sh-1)*sw+x)
    for y in range(sh): visit(y*sw); visit(y*sw+sw-1)
    while q:
        i=q.popleft(); x=i%sw; y=i//sw
        if x: visit(i-1)
        if x+1<sw: visit(i+1)
        if y: visit(i-sw)
        if y+1<sh: visit(i+sw)
    ratio=sum(visited)/len(visited)
    if ratio<0.01 or ratio>0.97: raise MediaError('無法可靠辨識前景')
    mask=Image.frombytes('L',(sw,sh),bytes(0 if x else 255 for x in visited))
    im.putalpha(ImageChops.multiply(im.getchannel('A'),mask.resize((w,h),Image.Resampling.LANCZOS)))
    return im


STATIC_PRESETS = {
    'whatsapp':(512,'WEBP',100000),
    'signal':(512,'WEBP',300000),
    'discord_sticker':(320,'PNG',512000),
    'discord_emoji':(128,'PNG',255000),
}

def _static_preset(blob,kind):
    try:
        with Image.open(io.BytesIO(blob)) as src:
            if getattr(src,'n_frames',1)>1:raise MediaError('此平台預設目前只支援靜態圖片')
    except OSError as e:raise MediaError('此平台預設目前只支援靜態圖片') from e
    size,fmt,limit=STATIC_PRESETS[kind]
    im=fit_square(load_image(blob),size)
    if fmt=='WEBP':
        for quality in (92,82,72,62,50,40,30,20,10):
            out=io.BytesIO();im.save(out,'WEBP',quality=quality,method=4)
            if out.tell()<=limit:return out.getvalue(),'17-'+kind+'.webp','image/webp'
    else:
        for candidate in (im,im.quantize(colors=256,method=Image.Quantize.FASTOCTREE),im.quantize(colors=128,method=Image.Quantize.FASTOCTREE)):
            out=io.BytesIO();candidate.save(out,'PNG',optimize=True)
            if out.tell()<=limit:return out.getvalue(),'17-'+kind+'.png','image/png'
    raise MediaError('檔案仍超出平台限制，請減少圖片細節')

def _convert_media(blob, kind='emoji', background=False):
    if not blob or len(blob)>MAX_INPUT: raise MediaError('檔案不可超過 16 MB')
    if kind not in ('emoji','sticker','png','webp','gif','video_sticker') and kind not in STATIC_PRESETS:
        raise MediaError('不支援的輸出格式')
    if background:
        try:
            with Image.open(io.BytesIO(blob)) as check:
                if getattr(check,'n_frames',1)>1: raise MediaError('圖片去背不支援動態素材')
        except OSError as e: raise MediaError('去背僅支援圖片') from e
        im=ai_remove_background(blob) if background=='ai' else remove_background(blob)
        buf=io.BytesIO(); im.save(buf,'PNG'); blob=buf.getvalue()
    if kind in STATIC_PRESETS:return _static_preset(blob,kind)
    if kind in ('sticker','png','webp'):
        im=load_image(blob)
        if kind=='sticker':
            im=fit_square(im,512)
        out=io.BytesIO()
        if kind=='png':
            im.save(out,'PNG')
            return out.getvalue(),'17-transparent.png','image/png'
        for quality in (90,80,65,50):
            out=io.BytesIO(); im.save(out,'WEBP',quality=quality,method=4)
            if kind=='webp' or out.tell()<=MAX_IMAGE: break
        if kind=='sticker' and out.tell()>MAX_IMAGE: raise MediaError('貼圖超過 512 KB')
        return out.getvalue(),'17-sticker.webp','image/webp'
    with tempfile.TemporaryDirectory() as d:
        p=pathlib.Path(d); src=p/'input'; src.write_bytes(blob)
        still=False
        try:
            with Image.open(io.BytesIO(blob)) as im:
                still=getattr(im,'n_frames',1)==1
                if still:
                    # Normalise image formats and EXIF orientation before ffmpeg.
                    load_image(blob).save(p/'still.png'); src=p/'still.png'
        except (OSError,Image.DecompressionBombError):
            pass
        size=512 if kind=='video_sticker' else 100
        fmt='gif' if kind=='gif' else 'webm'
        out=p/('result.'+fmt)
        vf=f'fps=30,scale={size}:{size}:force_original_aspect_ratio=decrease,format=rgba,pad={size}:{size}:(ow-iw)/2:(oh-ih)/2:color=black@0'
        ff=imageio_ffmpeg.get_ffmpeg_exe()
        pre=[ff,'-y','-hide_banner','-loglevel','error','-threads','2']
        if still: pre+=['-loop','1']
        pre+=['-i',str(src),'-t','3','-an','-vf',vf]
        if kind=='gif':
            try: subprocess.run(pre+['-loop','0',str(out)],check=True,timeout=30,capture_output=True)
            except (subprocess.SubprocessError,OSError) as e: raise MediaError('無法轉換此檔案') from e
            return out.read_bytes(),'17-animation.gif','image/gif'
        for crf in (32,40,48,55,63):
            try:
                subprocess.run(pre+['-c:v','libvpx-vp9','-pix_fmt','yuva420p','-auto-alt-ref','0','-deadline','good','-cpu-used','4','-b:v','0','-crf',str(crf),'-threads','2',str(out)],check=True,timeout=30,capture_output=True)
            except (subprocess.SubprocessError,OSError) as e: raise MediaError('無法轉換此檔案') from e
            if out.stat().st_size<=MAX_VIDEO:
                return out.read_bytes(),'17-video-sticker.webm' if kind=='video_sticker' else '17-emoji.webm','video/webm'
        raise MediaError('影片過大，請縮短或減少細節')

# U2-Net small model, downloaded once per instance and pinned to its known digest.
# Local CPU inference; no paid API or external image submission.
import hashlib
import threading
import urllib.request
_AI_LOCK=threading.Lock()
_AI_SESSION=None
MODEL_URL='https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx'
MODEL_SHA='309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8'

def _ai_remove_background_local(blob):
    global _AI_SESSION
    import numpy as np
    import onnxruntime as ort
    im=load_image(blob)
    if im.getchannel('A').getextrema()[0]<255: return im
    im.thumbnail((2000,2000),Image.Resampling.LANCZOS)
    with _AI_LOCK:
        if _AI_SESSION is None:
            p=pathlib.Path(os.environ.get('EMOJI_MODEL_PATH',str(pathlib.Path(tempfile.gettempdir())/'u2netp.onnx')))
            try:
                if not p.exists() or hashlib.sha256(p.read_bytes()).hexdigest()!=MODEL_SHA:
                    model=bounded_fetch(MODEL_URL,timeout=25,limit=5*1024*1024)
                    if hashlib.sha256(model).hexdigest()!=MODEL_SHA: raise ValueError('Invalid model')
                    p.write_bytes(model)
                options=ort.SessionOptions(); options.intra_op_num_threads=1;options.inter_op_num_threads=1
                options.enable_cpu_mem_arena=False; options.enable_mem_pattern=False
                _AI_SESSION=ort.InferenceSession(str(p),sess_options=options,providers=['CPUExecutionProvider'])
            except Exception as e: raise MediaError('AI模型暫時無法載入，請稍後重試或選擇純色去背') from e
        arr=np.asarray(im.convert('RGB').resize((320,320),Image.Resampling.LANCZOS),dtype=np.float32)/255.0
        arr=(arr-np.array([0.485,0.456,0.406],dtype=np.float32))/np.array([0.229,0.224,0.225],dtype=np.float32)
        pred=_AI_SESSION.run(None,{_AI_SESSION.get_inputs()[0].name:arr.transpose(2,0,1)[None,:,:,:]})[0].squeeze()
        low,high=float(pred.min()),float(pred.max())
        if high-low<1e-6: raise MediaError('AI無法辨識圖片前景')
        alpha=Image.fromarray(((pred-low)/(high-low)*255).clip(0,255).astype(np.uint8)).resize(im.size,Image.Resampling.LANCZOS)
        im.putalpha(ImageChops.multiply(im.getchannel('A'),alpha))
        return im

def ai_remove_background(blob):
    # Keep ONNX inference and its memory outside the long-lived web worker.
    # The subprocess exits after one image and yields CPU priority to health checks.
    with tempfile.TemporaryDirectory() as d:
        p=pathlib.Path(d);(p/'in').write_bytes(blob)
        try:
            subprocess.run([sys.executable,str(pathlib.Path(__file__).resolve()),'--ai-worker',str(p/'in'),str(p/'out.png')],check=True,timeout=70,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            return load_image((p/'out.png').read_bytes())
        except (OSError,subprocess.SubprocessError) as e:
            raise MediaError('AI 去背暫時無法完成，請稍後重試或使用純色去背') from None

# Limit concurrent CPU/memory work in the free single-instance runtime.
_CONVERT_LOCK=threading.Lock()
def convert_media(blob,kind='emoji',background=False):
    with _CONVERT_LOCK:
        return _convert_media(blob,kind,background)

if __name__=='__main__' and len(sys.argv)==4 and sys.argv[1]=='--ai-worker':
    try:os.nice(5)
    except (AttributeError,OSError):pass
    _ai_remove_background_local(pathlib.Path(sys.argv[2]).read_bytes()).save(sys.argv[3],'PNG')
