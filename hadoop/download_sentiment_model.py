"""Download a pinned public model into the project; verify advertised LFS hashes."""
import hashlib
import json
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parents[1]
repo = 'uer/roberta-base-finetuned-jd-binary-chinese'
folder = ROOT / 'models/jd-sentiment'
folder.mkdir(parents=True, exist_ok=True)
session = requests.Session()
session.proxies.update({'http':'http://127.0.0.1:7890','https':'http://127.0.0.1:7890'})
response = session.get('https://huggingface.co/api/models/'+repo, params={'blobs':'true'}, timeout=30)
response.raise_for_status()
info = response.json()
revision = info['sha']
files = {'config.json','vocab.txt','tokenizer_config.json','special_tokens_map.json','pytorch_model.bin','README.md'}
checks = {}
for item in info['siblings']:
    name = item['rfilename']
    if name not in files:
        continue
    path = folder/name
    expected = item.get('lfs',{}).get('sha256')
    if not path.exists() or (expected and hashlib.sha256(path.read_bytes()).hexdigest()!=expected):
        with session.get(f'https://huggingface.co/{repo}/resolve/{revision}/{name}',stream=True,timeout=(15,90)) as response:
            response.raise_for_status()
            temp=path.with_suffix(path.suffix+'.download')
            with temp.open('wb') as out:
                for block in response.iter_content(1024*1024): out.write(block)
            digest=hashlib.sha256(temp.read_bytes()).hexdigest()
            if expected and digest!=expected: raise ValueError('Hash mismatch: '+name)
            temp.replace(path)
    checks[name]=hashlib.sha256(path.read_bytes()).hexdigest()
    print(name,path.stat().st_size,flush=True)
(folder/'source.json').write_text(json.dumps({'model':repo,'revision':revision,'sha256':checks,'model_card':'https://huggingface.co/'+repo},indent=2),encoding='utf-8')
