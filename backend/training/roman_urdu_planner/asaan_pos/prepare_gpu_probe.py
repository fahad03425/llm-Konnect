"""Package a balanced, bounded GPU pilot from training rows only."""
import json
import random
import sys
import zipfile
from collections import defaultdict
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
from cpu_planner import read
ROOT=Path(__file__).parent

def main():
    review=ROOT/'artifacts/gpu_route_pilot_decision.json'
    if review.exists() and json.loads(review.read_text(encoding='utf-8')).get('decision')=='NO_GO':
        raise ValueError('A completed pilot missed its benchmarks. This script will not package another GPU run until its protocol is redesigned offline.')
    gate=json.loads((ROOT/'artifacts/gpu_probe_preflight.json').read_text(encoding='utf-8'))
    if gate['decision']!='GO':raise ValueError('Preflight must pass first')
    rows=read(ROOT/'data/gold_train.jsonl')+read(ROOT/'data/cpu_synthetic_train.jsonl')
    held={r['question'].strip().lower() for name in ['gold_validation','gold_test','cpu_audit_test','cpu_confirmation_test'] for r in read(ROOT/f'data/{name}.jsonl')}
    selected=[];seen=set();rng=random.Random(17)
    for status in ['ready','clarification','unsupported']:
        buckets=defaultdict(list)
        for row in rows:
            p=row['target']
            if p['status']==status:buckets[p['calculation'] if status=='ready' else p['reason']].append(row)
        for bucket in buckets.values():rng.shuffle(bucket)
        count=0
        while count<256:
            progress=False
            for key in sorted(buckets):
                while buckets[key]:
                    row=buckets[key].pop();q=row['question'].strip().lower()
                    if q not in seen and q not in held:break
                else:continue
                seen.add(q);p=row['target'];selected.append({'id':row['id'],'question':row['question'],'answer':{k:p[k] for k in ['status','calculation','reason']},'label_status':row['label_status'],'synthetic':row.get('synthetic',False),'source':'training split only'})
                count+=1;progress=True
                if count==256:break
            if not progress:raise ValueError('Insufficient distinct examples for '+status)
    rng.shuffle(selected)
    (ROOT/'data/gpu_probe_train.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in selected),encoding='utf-8')
    from gpu_route_probe import check
    check()
    cells=[]
    def cell(kind,source):
        item={'cell_type':kind,'metadata':{},'source':source.splitlines(True)}
        if kind=='code':item.update(execution_count=None,outputs=[])
        cells.append(item)
    cell('markdown','# Asaan POS: bounded Roman Urdu route pilot\n\nCPU preflight passed. This experiment trains only status + calculation + refusal reason, then uses the same CPU slot/catalog expander before and after training. 768 balanced training examples; maximum 80 optimizer steps. Synthetic policy examples are development evidence, not production certification. Select a GPU runtime (T4 or larger). Upload the new bundle below. Do not run the old full-plan training notebook.')
    cell('code','from google.colab import files\nfrom pathlib import Path\nimport zipfile, os\nuploaded = files.upload()\nbundle = next(n for n in uploaded if n.endswith(".zip") and "gpu_probe_bundle" in n)\nwith zipfile.ZipFile(bundle) as z:\n    for info in z.infolist():\n        target = (Path("/content") / info.filename).resolve()\n        if not target.is_relative_to(Path("/content")): raise ValueError("Invalid archive path")\n    z.extractall("/content")\nos.chdir("/content/asaan_gpu_probe")')
    cell('markdown','## Install dependencies\nRemove the incompatible optional torchao package that previously blocked PEFT. This pilot uses no TRL or datasets package and keeps Colab PyTorch.')
    cell('code','%pip uninstall -y torchao\n%pip install -q "transformers>=4.51,<5" "peft>=0.15,<1" accelerate "scikit-learn==1.9.0"')
    cell('code','!python gpu_route_probe.py --check-data')
    cell('markdown','## Run the capped paired experiment\nThe script checks CUDA, supervision length and hashes before training. It checkpoints every 20 steps. Rerunning in the same runtime resumes training; a completed run refuses to train again. Preserve the runtime until results download. No automatic second run.')
    cell('code','!python gpu_route_probe.py --max-steps 80')
    cell('code','import json\nOUT = Path("artifacts/gpu_route_probe").resolve()\nr = json.loads((OUT / "results.json").read_text())\nfor split in ["validation", "confirmation"]:\n    print("\\n", split)\n    for phase in ["baseline", "adapter"]:\n        m = r[phase][split]["metrics"]\n        print(phase, "status:", m["status"], "plan slots:", m["plan_slots"], "gate:", m["gpu_gate"])')
    cell('markdown','## Download the small adapter and paired reports\nReview ready precision, recall, calculation accuracy and exact-ready plans before considering any longer run. A lower loss alone is not acceptance.')
    cell('code','RESULT = Path("/content/asaan_gpu_route_pilot_results.zip")\nassert (OUT / "results.json").exists(), "Pilot did not finish"\nwith zipfile.ZipFile(RESULT, "w", zipfile.ZIP_DEFLATED) as z:\n    for path in (OUT / "adapter").rglob("*"):\n        if path.is_file(): z.write(path, path.relative_to(OUT).as_posix())\n    z.write(OUT / "results.json", "results.json")\nfiles.download(str(RESULT))')
    notebook=ROOT/'Asaan_POS_Bounded_GPU_Probe.ipynb'
    notebook.write_text(json.dumps({'cells':cells,'metadata':{'kernelspec':{'display_name':'Python 3','name':'python3'},'colab':{'name':notebook.name},'accelerator':'GPU'},'nbformat':4,'nbformat_minor':5},indent=2),encoding='utf-8')
    names=['gpu_route_probe.py','cpu_planner.py','compact_planner.py','offline_quality_gate.py','deterministic_slot_repair.py','retrieval_candidates.py','executor.py','calculation_catalog.json','schema.json','planner_policy.json','artifacts/cpu_planner.joblib','artifacts/gpu_probe_preflight.json','data/gold_train.jsonl','data/cpu_synthetic_train.jsonl','data/gold_validation.jsonl','data/cpu_confirmation_test.jsonl','data/gpu_probe_train.jsonl']
    bundle=ROOT/'asaan_pos_gpu_probe_bundle.zip'
    with zipfile.ZipFile(bundle,'w',zipfile.ZIP_DEFLATED) as z:
        for name in names:z.write(ROOT/name,'asaan_gpu_probe/'+name)
    print('Packaged',len(selected),'balanced examples;',round(bundle.stat().st_size/1024**2,2),'MB;',notebook)
if __name__=='__main__':main()
