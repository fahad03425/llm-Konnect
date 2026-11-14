"""Local Qwen candidate verification, with separate proposal and model scores."""
import argparse, hashlib, json, sys, time
from pathlib import Path
from urllib.request import Request,urlopen
sys.path.insert(0,str(Path(__file__).parent))
import numpy as np
from sklearn.metrics.pairwise import cosine_similarity
from cpu_planner import CPUPlanner,ROOT,read,feature_text,grouped_schema,benchmark
from compact_planner import CALCS,compact_from_full
SYSTEM='''You select the analytics route for a Roman Urdu pharmacy question. A learned classifier supplies a preferred route and alternatives with reviewed training examples. Verify the request against those meanings. Keep the preferred route when it fits; change only for an explicit conflict in the requested concept or operation. Retain temporal operation meaning: already-expired versus expiring-soon, and comparing periods versus a single total. A separate planner extracts the specific date values and grouping.
Invoice amount is not invoice count. Product revenue uses line subtotal. Batch lists are not batch counts. Below reorder is strict; equal-or-below includes equality. Future expiry lists are recorded EXPIRY_DATE filters, not forecasts. Quantities across unlike medicines require clarification for a combined total/ranking; product/unit breakdowns and named-product quantities are allowed. Plain profit needs gross/net clarification. Stock value needs cost or sale-price basis. Recorded customer/vendor balances do not require a particular name for an overall total. Generic purchases need basis/status clarification; all-status recorded orders and explicitly delivered prices are allowed. Prescriptions/Rx, exact split-tender amounts, net profit, trends and future demand are unsupported under this catalog.
Return only {"route": "status|calculation_or_reason"}, copying the exact route_key of the best matching option. This is classification, never calculate values or write SQL.'''

def main():
    p=argparse.ArgumentParser();p.add_argument('--model',default='qwen2.5:1.5b-instruct');p.add_argument('--split',default='gold_validation');p.add_argument('--limit',type=int);p.add_argument('--answerability-gate',action='store_true');p.add_argument('--device',choices=['cpu','gpu'],default='cpu');a=p.parse_args()
    system=SYSTEM if not a.answerability_gate else '''Select the exact calculation route for a Roman Urdu pharmacy request. Answerability has already been checked by a learned classifier. Return only {"route":"ready|calculation.id"}, copying an offered route_key.
Use the demonstrated question-to-route meanings. The preferred option is a trained classifier prediction; change it only when another option clearly fits better.
Distinguish requested outputs: sum of money, count of records, list of records, quantity of stock, and price are different. Lists (dikhao/list/report) do not request a count unless the question explicitly asks ginti/kitne/count/number of records. Stock quantity is not the number of batches. Below reorder means strictly less; at-or-below includes equal. Retain temporal intent: expired stock differs from expiring-soon stock; value of stock expiring-soon differs from value of all stock. Comparing two periods differs from a single total. Other components extract specific dates, grouping and product names after this calculation is selected.'''
    cpu=CPUPlanner.load(ROOT/'artifacts/cpu_planner.joblib');scope=grouped_schema()
    training=read(ROOT/'data/gold_train.jsonl')+read(ROOT/'data/cpu_synthetic_train.jsonl')
    eval_path=ROOT/f'data/{a.split}.jsonl';rows=read(eval_path)
    if a.limit:
        rows=[r for status in ['ready','clarification','unsupported'] for r in [x for x in rows if x['target']['status']==status][:a.limit]]
    if {r['question'].casefold() for r in training}&{r['question'].casefold() for r in rows}:raise ValueError('Question overlap')
    labels=[r['target']['status']+'|'+(r['target']['calculation'] if r['target']['status']=='ready' else r['target']['reason']) for r in training]
    features=cpu.route.vectorizer;matrix=features.transform([feature_text(r['question']) for r in training]);classes=cpu.route.model.classes_
    folder=ROOT/'artifacts/qwen_candidate_eval';folder.mkdir(exist_ok=True)
    protocol=hashlib.sha256((a.device+system+Path(__file__).read_text()+hashlib.sha256((ROOT/'artifacts/cpu_planner.joblib').read_bytes()).hexdigest()).encode()).hexdigest()
    cache_file=folder/'progress.jsonl';cache={}
    if cache_file.exists():
        for line in cache_file.read_text(encoding='utf-8').splitlines():
            x=json.loads(line);cache[x['key']]=x
    results=[];proposals=[];start=time.monotonic()
    for row in rows:
        q=row['question'];text=feature_text(q);query=features.transform([text]);scores=cpu.route.model.decision_function(query)[0]
        proposal=cpu.predict(q,scope)
        ranked=np.array([i for i in np.argsort(scores)[::-1] if not a.answerability_gate or str(classes[i]).split('|',1)[0]==proposal['status']][:3]);similarity=cosine_similarity(query,matrix)[0];options=[]
        for rank,index in enumerate(ranked):
            route=str(classes[index]);status,value=route.split('|',1)
            info={'route_key':route,'status':status,'route':value,'preferred':rank==0}
            if status=='ready':info['meaning']={k:CALCS[value][k] for k in ['op','field','fields','condition','formula','price_field'] if k in CALCS[value]};info['operation']=CALCS[value]['op']
            indices=[i for i,label in enumerate(labels) if label==route];nearest=sorted(indices,key=lambda i:similarity[i],reverse=True)[:2]
            info['training_examples']=[training[i]['question'] for i in nearest];options.append(info)
        user=json.dumps({'question':q,'options':options},ensure_ascii=False,separators=(',',':'))
        key=hashlib.sha256((protocol+a.model+user).encode()).hexdigest()
        if a.answerability_gate and proposal['status']!='ready':
            record={'choice':None,'raw':'','source':'learned CPU answerability gate; no Qwen call'}
        elif key in cache:record=cache[key]
        else:
            body={'model':a.model,'stream':False,'messages':[{'role':'system','content':system}]+[message for option in reversed(options) for example in option['training_examples'][:1] for message in [{'role':'user','content':json.dumps({'question':example},ensure_ascii=False)},{'role':'assistant','content':json.dumps({'route':option['route_key']})}]]+[{'role':'user','content':user}], 'format':{'type':'object','properties':{'route':{'type':'string','enum':[str(classes[i]) for i in ranked]}},'required':['route'],'additionalProperties':False},'options':{'num_gpu':99 if a.device=='gpu' else 0,'num_ctx':4096,'num_predict':100,'temperature':0,'seed':17},'keep_alive':'30m'}
            with urlopen(Request('http://127.0.0.1:11434/api/chat',data=json.dumps(body).encode(),headers={'Content-Type':'application/json'}),timeout=600) as response:answer=json.load(response)
            raw=answer['message']['content']
            try:
                parsed=json.loads(raw);routes=[str(classes[i]) for i in ranked];valid=parsed.get('route') in routes;choice=routes.index(parsed['route']) if valid else None
            except (KeyError,TypeError,ValueError):choice=None;valid=False
            record={'key':key,'raw':raw,'choice':choice if valid else None,'model':a.model,'gpu_requested':a.device=='gpu','prompt_eval_count':answer.get('prompt_eval_count'),'eval_count':answer.get('eval_count')}
            with cache_file.open('a',encoding='utf-8') as f:f.write(json.dumps(record,ensure_ascii=False)+'\n')
        choice=record['choice'];selected=str(classes[ranked[choice]]) if choice is not None else None
        expected=compact_from_full(row['target']);proposal=cpu.predict(q,scope);prediction=proposal if a.answerability_gate and proposal['status']!='ready' else (cpu.predict(q,scope,route_decision=selected) if selected else cpu.abstain('clarification','clarify_plan:invalid_qwen_output'))
        results.append({'id':row['id'],'question':q,'expected':expected,'predicted':prediction,'qwen_route':selected,'proposal_route':str(classes[ranked[0]]),'choice':choice,'raw':record['raw'],'options':options})
        proposals.append({'expected':expected,'predicted':proposal})
        with (folder/f'rows_{protocol[:10]}_{a.model.replace(chr(58),chr(95))}_{a.split}.jsonl').open('a',encoding='utf-8') as journal:journal.write(json.dumps(results[-1],ensure_ascii=False)+'\n')
        print(a.split,len(results),'/',len(rows),'choice',choice,'elapsed',round(time.monotonic()-start),flush=True)
    metrics=benchmark(results);proposal_metrics=benchmark(proposals)
    raw_status=sum(r['qwen_route'] is not None and r['qwen_route'].split('|',1)[0]==r['expected']['status'] for r in results)/len(results)
    ready=[r for r in results if r['expected']['status']=='ready'];raw_calc=sum(r['qwen_route']=='ready|'+r['expected']['calculation'] for r in ready)/len(ready)
    metrics['gpu_gate']['raw_qwen_calculation_accuracy']=raw_calc
    if raw_calc < .90:
        metrics['gpu_gate']['decision']='NO_GO'
        metrics['gpu_gate']['failed_checks'].append('raw_qwen_calculation_accuracy')
    ps=json.load(urlopen('http://127.0.0.1:11434/api/ps'));vram=sum(m.get('size_vram',0) for m in ps['models'] if m['name']==a.model)
    metrics['gpu_gate']['gpu_used']=vram>0
    report={'answerability_gate':a.answerability_gate,'method':'Qwen verifier assisted by learned CPU proposals and training-only examples; not standalone adapter','model':a.model,'device_requested':a.device,'gpu_used':vram>0,'vram_bytes':vram,'evaluation_sha256':hashlib.sha256(eval_path.read_bytes()).hexdigest(),'evaluation_n':len(rows),'protocol':protocol,'metrics':metrics,'proposal_metrics':proposal_metrics,'raw_status_accuracy':None if a.answerability_gate else raw_status,'raw_ready_calculation_accuracy':raw_calc,'results':results}
    output=folder/f'{a.model.replace(":","_")}_{a.split}_{len(rows)}_{protocol[:10]}_{'gated' if a.answerability_gate else 'ungated'}.json';output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print('QWEN',metrics['gpu_gate'],'raw status',None if a.answerability_gate else raw_status,'raw calc',raw_calc,'VRAM',vram,'report',output,flush=True)
if __name__=='__main__':main()
