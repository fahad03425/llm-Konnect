"""Explicit, read-only pilot of the qualified semantic planner; normal chat stays disabled."""
import argparse
import json
import sys
from datetime import datetime,date
from pathlib import Path
from zoneinfo import ZoneInfo
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from app.analytics.asaan_pos import read_snapshot
from training.roman_urdu_planner.asaan_pos.semantic_v3.planner import SemanticPlanner
from training.roman_urdu_planner.asaan_pos.semantic_v3.execution import hints,execute
from training.roman_urdu_planner.asaan_pos.semantic_v3.evaluate import PATHS,SELECTED,COLUMNS,ROOT,verify

def main():
 parser=argparse.ArgumentParser()
 parser.add_argument('--question',required=True)
 parser.add_argument('--model',default='qwen2.5:3b')
 parser.add_argument('--qualification-attempt',default='attempt_006')
 parser.add_argument('--as-of',type=date.fromisoformat,default=datetime.now(ZoneInfo('Asia/Karachi')).date())
 args=parser.parse_args()
 artifact=ROOT/'artifacts'/args.qualification_attempt
 frozen=verify(artifact)
 if not (artifact/'gate.json').exists():raise SystemExit('Pilot blocked: qualification is incomplete.')
 gate=json.loads((artifact/'gate.json').read_text(encoding='utf-8'))
 if gate['decision']!='GO_CONTROLLED_GPU_INFERENCE':raise SystemExit('Pilot blocked: qualification gate has not passed.')
 if args.model!=frozen['model']:raise SystemExit('Pilot blocked: this model has not been qualified.')
 with read_snapshot(PATHS,SELECTED) as (raw,_conn,_schemas):
  tables={name:[{column:row.get(column) for column in COLUMNS[name]} for row in rows] for name,rows in raw.items()}
 prediction=SemanticPlanner(args.model).predict(args.question,hints(args.question,tables))
 result=execute(args.question,prediction,tables,today=args.as_of)
 print(json.dumps({'question':args.question,'as_of':str(args.as_of),'result':result,'prediction':prediction},ensure_ascii=False,indent=2,default=str))

if __name__=='__main__':main()
