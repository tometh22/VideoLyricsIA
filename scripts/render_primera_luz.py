"""Render the original public tutorial assets. Requires numpy, Pillow and ffmpeg."""
from pathlib import Path
import subprocess
import wave

import numpy as np
from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parents[1] / "lyricgen/frontend/public/demo/primera-luz"
LYRICS = [
    (0, "Primera luz", "i e a u", [62, 65, 69, 67]),
    (7.5, "Despierta el mar", "e ie a e a", [65, 67, 69, 70, 69]),
    (15, "Mi voz dibuja", "i o i u a", [67, 69, 72, 70, 67]),
    (22.5, "Un nuevo lugar", "u ue o u a", [65, 67, 65, 64, 62]),
]
FORMANTS = {"a": (800, 1200, 2500), "e": (500, 1850, 2500),
            "i": (300, 2200, 3000), "o": (480, 900, 2400), "u": (330, 800, 2200)}
RATE = 22050
DURATION = 30

def soundtrack():
    music = np.zeros(RATE * DURATION)
    for start, _, vowels, notes in LYRICS:
        beat = 6 / len(notes)
        for n, (vowel, note) in enumerate(zip(vowels.split(), notes)):
            t = np.arange(int(RATE * beat)) / RATE
            f = 440 * 2 ** ((note - 69) / 12)
            voice = np.zeros_like(t)
            for h in range(1, 23):
                gain = sum(np.exp(-((h*f-formant)/180)**2) for formant in FORMANTS[vowel[-1]])
                voice += (0.18 + gain) * np.sin(2*np.pi*h*f*t) / h**0.7
            env = np.minimum(1, t*12) * np.minimum(1, (beat-t)*6)
            i = round((start + n*beat) * RATE)
            music[i:i+len(t)] += voice*env
        for n in range(12):
            t = np.arange(round(.56*RATE))/RATE
            f = 440*2**((notes[0]-81+[0,7,12,7][n%4])/12)
            i = round((start+n*.625)*RATE)
            music[i:i+len(t)] += .21*np.sin(2*np.pi*f*t)*np.exp(-5*t)*np.minimum(1,t*50)
    with wave.open(str(OUT / "primera-luz.wav"), "wb") as audio:
        audio.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        audio.writeframes(np.asarray(music / np.max(np.abs(music)) * 28000, dtype="<i2").tobytes())

def render(width, height, filename, output_size):
    y,x = np.mgrid[0:height,0:width]
    light = np.exp(-((x-width*.57)**2+(y-height*.55)**2)/(width*.3)**2)
    ramp = np.clip(y/height,0,1)
    background = np.stack([12+80*ramp+85*light,18+20*ramp+62*light,43+40*ramp+36*light],axis=-1)
    image = Image.fromarray(background.astype("uint8"))
    draw = ImageDraw.Draw(image)
    radius = width*.10
    cx,cy = width*.57,height*.53
    draw.ellipse((cx-radius,cy-radius,cx+radius,cy+radius),fill="#ffbd85")
    for i in range(4):
        horizon = height*(.58+i*.065)+height*.04*np.sin(x[0]/width*7+i)
        draw.polygon([(0,height),*zip(x[0],horizon),(width,height)],fill=["#755071","#513e63","#342f51","#211f39"][i])
    font = ImageFont.truetype("Arial.ttf", round(width*.065))
    fps = 12
    cmd = ["ffmpeg","-loglevel","error","-y","-f","rawvideo","-pix_fmt","rgb24","-s",f"{width}x{height}","-r",str(fps),"-i","-","-i",str(OUT/"primera-luz.wav"),"-vf",f"scale={output_size}:flags=lanczos","-c:v","libx264","-preset","fast","-crf","23","-pix_fmt","yuv420p","-c:a","aac","-movflags","+faststart",str(OUT/filename)]
    with subprocess.Popen(cmd,stdin=subprocess.PIPE) as enc:
        for n in range(DURATION*fps):
            frame=image.copy()
            d=ImageDraw.Draw(frame)
            line=LYRICS[n//90][1]
            d.text((width*.50,height*.78),line,font=font,anchor="mm",fill="#fff5dd")
            d.line((width*.2,height*.87,width*(.2+.6*(n%90)/89),height*.87),fill="#ffbd85",width=2)
            if n==36 and width>height:
                frame.resize((1280,720),Image.Resampling.LANCZOS).save(OUT/'thumbnail.jpg',quality=89)
            enc.stdin.write(frame.tobytes())
        enc.stdin.close()
        if enc.wait(): raise RuntimeError("ffmpeg failed")

if __name__ == "__main__":
    OUT.mkdir(parents=True,exist_ok=True)
    soundtrack()
    render(640,360,"lyric.mp4","1920:1080")
    render(360,640,"vertical.mp4","1080:1920")
