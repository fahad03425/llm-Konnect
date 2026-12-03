"""Local learned-answerability and retrieval-assisted Qwen calculation planner."""
import argparse,hashlib,json,sys
from pathlib import Path
from urllib.request import Request,urlopen
sys.path.insert(0,str(Path(__file__).parent))
import numpy as np
from sklearn.metrics.pairwise import cosine_similarity
from cpu_planner import CPUPlanner,ROOT,read,feature_text,grouped_schema
from compact_planner import CALCS
SYSTEM='Select the exact calculation route for a Roman Urdu pharmacy request. Answerability has already been checked by a learned classifier. Return only {"route":"ready|calculation.id"}, copying an offered route_key.\nUse the demonstrated question-to-route meanings. The preferred option is a trained classifier prediction; change it only when another option clearly fits better.\nDistinguish requested outputs: sum of money, count of records, list of records, quantity of stock, and price are different. Lists (dikhao/list/report) do not request a count unless the question explicitly asks ginti/kitne/count/number of records. Stock quantity is not the number of batches. Below reorder means strictly less; at-or-below includes equal. Retain temporal intent: expired stock differs from expiring-soon stock; value of stock expiring-soon differs from value of all stock. Comparing two periods differs from a single total. Other components extract specific dates, grouping and product names after this calculation is selected.'

class AssistedPlanner:
    def __init__(self,model='qwen2.5:3b',device='gpu',verify=True):
        if verify:
            gate=json.loads((ROOT/'artifacts/qwen_candidate_eval/aggregate_decision.json').read_text())
            if gate['decision']!='GO' or gate['models']!=[model]:raise ValueError('This assisted model has not passed all required benchmarks')
            for name,digest in gate['runtime_files'].items():
                if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=digest:raise ValueError('Verified runtime file changed: '+name)
        self.model=model;self.device=device;self.cpu=CPUPlanner.load(ROOT/'artifacts/cpu_planner.joblib');self.scope=grouped_schema()
        self.training=read(ROOT/'data/gold_train.jsonl')+read(ROOT/'data/cpu_synthetic_train.jsonl')
        self.labels=[r['target']['status']+'|'+(r['target']['calculation'] if r['target']['status']=='ready' else r['target']['reason']) for r in self.training]
        self.features=self.cpu.route.vectorizer;self.matrix=self.features.transform([feature_text(r['question']) for r in self.training]);self.classes=self.cpu.route.model.classes_

    def prepare(self,q):
        proposal=self.cpu.predict(q,self.scope)
        if proposal['status']!='ready':return proposal,[]
        query=self.features.transform([feature_text(q)]);scores=self.cpu.route.model.decision_function(query)[0]
        ranked=[i for i in np.argsort(scores)[::-1] if str(self.classes[i]).split('|',1)[0]==proposal['status']][:3]
        similarity=cosine_similarity(query,self.matrix)[0];options=[]
        for rank,index in enumerate(ranked):
            route=str(self.classes[index]);status,value=route.split('|',1)
            info={'route_key':route,'status':status,'route':value,'preferred':rank==0}
            info['meaning']={k:CALCS[value][k] for k in ['op','field','fields','condition','formula','price_field'] if k in CALCS[value]};info['operation']=CALCS[value]['op']
            indices=[i for i,label in enumerate(self.labels) if label==route];nearest=sorted(indices,key=lambda i:similarity[i],reverse=True)[:2]
            info['training_examples']=[self.training[i]['question'] for i in nearest];options.append(info)
        return proposal,options

    def request(self,q,options):
        user=json.dumps({'question':q,'options':options},ensure_ascii=False,separators=(',',':'))
        return {'model':self.model,'stream':False,'messages':[{'role':'system','content':SYSTEM}]+[message for option in reversed(options) for example in option['training_examples'][:1] for message in [{'role':'user','content':json.dumps({'question':example},ensure_ascii=False)},{'role':'assistant','content':json.dumps({'route':option['route_key']})}]]+[{'role':'user','content':user}], 'format':{'type':'object','properties':{'route':{'type':'string','enum':[o['route_key'] for o in options]}},'required':['route'],'additionalProperties':False},'options':{'num_gpu':99 if self.device=='gpu' else 0,'num_ctx':4096,'num_predict':100,'temperature':0,'seed':17},'keep_alive':'30m'}

    def predict(self,q):
        proposal,options=self.prepare(q)
        if not options:return {'plan':proposal,'qwen_called':False,'raw_route':None}
        body=self.request(q,options)
        with urlopen(Request('http://127.0.0.1:11434/api/chat',data=json.dumps(body).encode(),headers={'Content-Type':'application/json'}),timeout=600) as response:answer=json.load(response)
        raw=answer['message']['content']
        try:route=json.loads(raw).get('route')
        except (ValueError,AttributeError):route=None
        if route not in [o['route_key'] for o in options]:plan=self.cpu.abstain('clarification','clarify_plan:invalid_qwen_output')
        else:plan=self.cpu.predict(q,self.scope,route_decision=route)
        return {'plan':plan,'qwen_called':True,'raw_route':route,'raw_output':raw}

def main():
    p=argparse.ArgumentParser();p.add_argument('--question',required=True);p.add_argument('--device',choices=['cpu','gpu'],default='gpu');a=p.parse_args()
    print(json.dumps(AssistedPlanner(device=a.device).predict(a.question),ensure_ascii=False,indent=2))
if __name__=='__main__':main()
