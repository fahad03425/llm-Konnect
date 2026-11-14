"""Use cached Qwen CPU embeddings as language features; never use GPU.

All prototypes are selected from training data. Embeddings are checkpointed
by model/text hash. Evaluation labels never enter fitting or prototype choice.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import random
import sys
from collections import defaultdict
from pathlib import Path
from urllib.request import Request,urlopen
import numpy as np
from scipy.sparse import csr_matrix,hstack
from sklearn.preprocessing import normalize
from sklearn.svm import LinearSVC
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.pipeline import FeatureUnion
sys.path.insert(0,str(Path(__file__).parent))
from cpu_planner import CPUPlanner,read,grouped_schema,benchmark,feature_text,encoding
from compact_planner import compact_from_full,valid_compact
ROOT=Path(__file__).parent

def training_subset(rows):
    groups=defaultdict(list)
    for r in rows:
        p=r['target'];label=p['status']+'|'+(p['calculation'] if p['status']=='ready' else p['reason']);groups[label].append(r)
    rng=random.Random(867)
    chosen={r['id']:r for r in rows if not r.get('synthetic')}
    for label,items in sorted(groups.items()):
        for r in rng.sample(items,min(16,len(items))):chosen[r['id']]=r
    # Preserve a few examples of each observed filter/group/sort output, so
    # rare requested fields do not disappear during prototype reduction.
    for slot in ('filters','group_by','sort'):
        groups=defaultdict(list)
        for r in rows:
            if r['target']['status']=='ready':groups[encoding(r['target'][slot])].append(r)
        for items in groups.values():
            for r in rng.sample(items,min(4,len(items))):chosen[r['id']]=r
    return list(chosen.values())

def embeddings(texts,model='qwen2.5:1.5b-instruct'):
    path=ROOT/'artifacts/qwen_cpu_embedding_cache.jsonl'
    path.parent.mkdir(parents=True,exist_ok=True)
    def key(text):return hashlib.sha256((model+'\n'+text).encode()).hexdigest()
    cache={}
    if path.exists():
        for line in path.read_text(encoding='utf-8').splitlines():
            try:
                item=json.loads(line);cache[item['key']]=item['vector']
            except (ValueError,KeyError):continue
    missing=list(dict.fromkeys(t for t in texts if key(t) not in cache))
    print(f'CPU embeddings: cached={len(texts)-len(missing)}, missing={len(missing)}; num_gpu=0',flush=True)
    for start in range(0,len(missing),8):
        batch=missing[start:start+8]
        body={'model':model,'input':batch,'options':{'num_gpu':0},'keep_alive':'10m'}
        request=Request('http://127.0.0.1:11434/api/embed',data=json.dumps(body).encode(),headers={'Content-Type':'application/json'})
        output=json.load(urlopen(request,timeout=120))
        vectors=output.get('embeddings',[])
        if len(vectors)!=len(batch) or any(len(v)!=1536 for v in vectors):raise ValueError('Unexpected embedding response')
        with path.open('a',encoding='utf-8') as f:
            for text,vector in zip(batch,vectors):
                record={'key':key(text),'vector':vector};f.write(json.dumps(record,separators=(',',':'))+'\n');cache[record['key']]=vector
        print(f'Encoded {min(start+8,len(missing))}/{len(missing)} on CPU',flush=True)
    return np.asarray([cache[key(t)] for t in texts],dtype=np.float32)

class SemanticHead:
    def __init__(self,texts,vectors,labels):
        self.vectorizer=FeatureUnion([('char',TfidfVectorizer(analyzer='char_wb',ngram_range=(2,5),sublinear_tf=True)),('word',TfidfVectorizer(ngram_range=(1,3),sublinear_tf=True))])
        sparse=self.vectorizer.fit_transform(texts)
        features=hstack([sparse,csr_matrix(normalize(vectors)*2.0)],format='csr')
        self.constant=labels[0] if len(set(labels))==1 else None
        self.model=None if self.constant is not None else LinearSVC(C=2,class_weight='balanced',random_state=42)
        if self.model is not None:self.model.fit(features,labels)
    def predict(self,texts,vectors):
        if self.constant is not None:return [self.constant]*len(texts)
        features=hstack([self.vectorizer.transform(texts),csr_matrix(normalize(vectors)*2.0)],format='csr')
        return list(self.model.predict(features))

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--input',type=Path,default=ROOT/'data/cpu_confirmation_test.jsonl');parser.add_argument('--output',type=Path,default=ROOT/'artifacts/semantic_cpu_confirmation.json');args=parser.parse_args()
    train=training_subset(read(ROOT/'data/gold_train.jsonl')+read(ROOT/'data/cpu_synthetic_train.jsonl'))
    evaluation=read(args.input)
    if {r['question'].casefold() for r in train}&{r['question'].casefold() for r in evaluation}:raise ValueError('Question leakage')
    vectors=embeddings([r['question'] for r in train+evaluation]);train_vec=vectors[:len(train)];eval_vec=vectors[len(train):]
    target=[compact_from_full(r['target']) for r in train]
    labels=[p['status']+'|'+(p['calculation'] if p['status']=='ready' else p['reason']) for p in target]
    route=SemanticHead([feature_text(r['question']) for r in train],train_vec,labels)
    routes=route.predict([feature_text(r['question']) for r in evaluation],eval_vec)
    cpu=CPUPlanner.load(ROOT/'artifacts/cpu_planner.joblib');scope=grouped_schema()
    ready_idx=[i for i,p in enumerate(target) if p['status']=='ready']
    heads={slot:SemanticHead([feature_text(train[i]['question'],target[i]['calculation']) for i in ready_idx],train_vec[ready_idx],[encoding(target[i][slot]) for i in ready_idx]) for slot in ('group_by','filters')}
    results=[]
    for i,(r,decision) in enumerate(zip(evaluation,routes)):
        pred=cpu.predict(r['question'],scope,route_decision=decision)
        if pred['status']=='ready':
            for slot,head in heads.items():pred[slot]=json.loads(head.predict([feature_text(r['question'],pred['calculation'])],eval_vec[i:i+1])[0])
            if not valid_compact(pred):pred=cpu.abstain('clarification','clarify_plan:invalid_prediction')
        results.append({'id':r['id'],'question':r['question'],'expected':compact_from_full(r['target']),'predicted':pred})
    report={'method':'Qwen pretrained CPU embeddings plus learned planner heads','gpu_used':False,'num_gpu':0,'train_prototypes':len(train),'evaluation_n':len(evaluation),'evaluation_sha256':hashlib.sha256(args.input.read_bytes()).hexdigest(),'metrics':benchmark(results),'results':results}
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report['metrics']['gpu_gate']),flush=True);print(report['metrics']['status']['ready_precision'],report['metrics']['status']['ready_recall'],report['metrics']['plan_slots']['exact_compact_plan_on_ready'],flush=True)
if __name__=='__main__':main()
