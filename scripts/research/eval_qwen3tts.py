import os
from pathlib import Path
_PROJECT = Path(os.environ.get("SIMUL_PROJECT_ROOT", str(Path(__file__).resolve().parents[2])))
_RESEARCH = Path(os.environ.get("SIMUL_RESEARCH_ROOT", str(Path.home() / "Audio" / "cascade-research")))
_EVAL = Path(os.environ.get("SIMUL_EVAL_DATA_ROOT", str(_PROJECT / "data" / "eval")))
import sys, os, time, json, subprocess
import numpy as np, torch, soundfile as sf
sys.path.insert(0,str(_PROJECT))
from qwen_tts import Qwen3TTSModel
from qwen_asr import Qwen3ASRModel
from app.languages import LANGUAGES
ROOT=str(_RESEARCH)
LANGS = [
 ('zh','委员会在长时间讨论后批准了新预算。'),
 ('en','The committee approved the new budget after a long discussion.'),
 ('ja','委員会は長時間の議論の末、新しい予算を承認しました。'),
 ('ko','위원회는 오랜 논의 끝에 새 예산을 승인했습니다.'),
 ('de','Der Ausschuss genehmigte den neuen Haushalt nach einer langen Diskussion.'),
 ('es','El comité aprobó el nuevo presupuesto tras una larga discusión.'),
 ('fr','Le comité a approuvé le nouveau budget après une longue discussion.'),
 ('it','Il comitato ha approvato il nuovo bilancio dopo una lunga discussione.'),
 ('ru','Комитет утвердил новый бюджет после долгого обсуждения.'),
]
def vram():
    out=subprocess.check_output(['nvidia-smi','--query-gpu=memory.used,memory.free','--format=csv,noheader,nounits']).decode().strip()
    a,b=[int(x) for x in out.split(',')]; return {'used_mib':a,'free_mib':b}
print('loading tts...',flush=True)
tts=Qwen3TTSModel.from_pretrained(str(_PROJECT/'models'/'Qwen3-TTS-12Hz-0.6B-CustomVoice'), dtype=torch.bfloat16, device_map='cuda:0')
print('tts loaded',vram(),flush=True)
# warmup
tts.generate_custom_voice(text='你好，这是一次预热测试。', speaker='Vivian', language='Chinese')
print('warmup done',flush=True)
results=[]
for code,text in LANGS:
    spk=LANGUAGES[code].default_voice; lang=LANGUAGES[code].tts_name
    t=time.perf_counter()
    wavs,sr=tts.generate_custom_voice(text=text, speaker=spk, language=lang)
    wall=time.perf_counter()-t
    wav=np.asarray(wavs[0],dtype=np.float32).reshape(-1)
    path=f'{ROOT}/outputs/qwen3tts/lang_{code}.wav'; sf.write(path,wav,sr)
    dur=len(wav)/sr
    r={'name':f'lang_{code}','text':text,'out':path,'wall_ms':round(wall*1000,1),'audio_dur_s':round(dur,2),'rtf':round(wall/dur,3),'vram':vram()}
    results.append(r); print('DONE',code,round(wall*1000),r['rtf'],flush=True)
print('loading asr...',flush=True)
asr=Qwen3ASRModel.from_pretrained(str(_PROJECT/'models'/'Qwen3-ASR-1.7B'), dtype=torch.bfloat16, device_map='cuda:0', max_inference_batch_size=1, max_new_tokens=512)
for r in results:
    wav,sr=sf.read(r['out'],dtype='float32'); t=time.perf_counter()
    out=asr.transcribe(audio=(wav,sr),language=None)[0]
    r['asr_text']=out.text.strip(); r['asr_lang']=getattr(out,'language',None); r['asr_ms']=round((time.perf_counter()-t)*1000,1)
    print(r['name'],'->',r['asr_lang'],'|',r['asr_text'],flush=True)
summary={'model':'Qwen3-TTS-12Hz-0.6B-CustomVoice','sample_rate':sr,'vram_end':vram(),'max_alloc_gb':round(torch.cuda.max_memory_allocated()/1e9,2),'results':results}
json.dump(summary,open(f'{ROOT}/outputs/qwen3tts/results.json','w'),ensure_ascii=False,indent=2)
print('ALL DONE',vram(),summary['max_alloc_gb'],flush=True)
