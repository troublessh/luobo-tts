import sys, time, wave
sys.path.insert(0, "/home/ubuntu/tts-test")
from tts_common import make_tts
import soundfile as sf

t0 = time.time()
tts = make_tts()
print(f"load_time={time.time()-t0:.2f}s sample_rate={tts.sample_rate} speakers={tts.num_speakers}")
text = "兄弟，我是萝卜，今天天气不错。"
t0 = time.time()
audio = tts.generate(text, sid=0, speed=1.0)
dt = time.time() - t0
dur = len(audio.samples) / audio.sample_rate
print(f"text_chars={len(text)} synth_time={dt:.2f}s audio_dur={dur:.2f}s rtf={dt/dur:.3f} samples={len(audio.samples)}")
sf.write("/home/ubuntu/tts-test/sanity.wav", audio.samples, samplerate=audio.sample_rate)
print("wrote /home/ubuntu/tts-test/sanity.wav")
