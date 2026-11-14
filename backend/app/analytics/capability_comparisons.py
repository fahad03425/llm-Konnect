"""Descriptive comparisons only; no unobserved activity or forecasts inferred."""
import calendar,copy
from datetime import timedelta,date
from decimal import Decimal

def compare_recorded(plan,ds,today,context):
    from app.analytics.capability_engine import _numeric,_period,answer,clarify,unsupported
    filters=plan['filters'];groups=plan['group']
    if filters.get('weekday')=='weekend_vs_weekdays':
        if set(filters)-{'weekday'} or groups not in ([],['weekday']):return unsupported('unmapped weekday comparison condition')
        bounds=_period(plan,context,today)
        if isinstance(bounds,dict):return bounds
        basis=context.get('weekday_comparison_basis')
        if basis not in {'recorded_total','per_recorded_day'}:
            return clarify('weekday_comparison_basis','Weekend aur weekdays ko kis basis par compare karna hai?', [('Recorded sales totals; group sizes different ho sakte hain','recorded_total'),('Har recorded sales day ka average; unrecorded days excluded','per_recorded_day')])
        p=dict(plan,operation='sum' if plan['metric']!='invoice_count' else 'count',group=['day'],filters={})
        result=_numeric(p,ds,context,today)
        if result['status']!='answer':return result
        buckets={'weekday':[],'weekend':[]}
        for d,value in result['result']['rows']:buckets['weekend' if date.fromisoformat(d).weekday()>=5 else 'weekday'].append(Decimal(str(value)))
        output=[]
        for key,values in buckets.items():output.append([key,len(values),float(sum(values)/len(values) if basis=='per_recorded_day' and values else sum(values)) if values else None])
        out=answer(dict(columns=['day_kind','recorded_days','value'],rows=output),[],ds,today,'Observed weekday/weekend comparison; missing/unrecorded days are not inferred as zero',comparison_basis=basis)
        out['sources']=result['sources'];return out
    if set(filters)-{'product','category'}:return unsupported('unmapped comparison filter')
    token=plan['time']
    if token=='today_vs_yesterday':periods=[(today-timedelta(days=1),today),(today,today+timedelta(days=1))]
    elif token=='current_month_vs_previous_month':
        basis=context.get('month_comparison_basis')
        if basis not in {'full_previous','matched_to_date'}:
            return clarify('month_comparison_basis','Is month-to-date ko pichlay mahine ke kis hisse se compare karna hai?', [('Pichla mukammal calendar month; periods unequal ho sakte hain','full_previous'),('Pichlay mahine ki isi tareekh tak','matched_to_date')])
        end=today.replace(day=1);previous=(end-timedelta(days=1)).replace(day=1)
        cutoff=end if basis=='full_previous' else previous.replace(day=min(today.day,calendar.monthrange(previous.year,previous.month)[1]))+timedelta(days=1)
        periods=[(previous,cutoff),(end,today+timedelta(days=1))]
    elif token.startswith('month_compare:'):
        parts=token.split(':')
        if len(parts)!=3:return unsupported('operation:comparison time convention '+token)
        m1,m2=int(parts[1]),int(parts[2])
        if not (1<=m1<=12 and 1<=m2<=12):return unsupported('operation:comparison time convention '+token)
        y1=today.year if m1<=today.month else today.year-1
        y2=today.year if m2<=today.month else today.year-1
        start1=date(y1,m1,1);end1=date(y1+(m1==12),(m1%12)+1,1)
        start2=date(y2,m2,1);end2=date(y2+(m2==12),(m2%12)+1,1)
        periods=[(start1,end1),(start2,end2)]
    else:return unsupported('operation:comparison time convention '+token)
    results=[]
    for start,end in periods:
        p=dict(plan,operation='count' if plan['metric']=='invoice_count' else 'sum',time='date_range:'+str(start)+':'+str(end-timedelta(days=1)))
        ctx={k:v for k,v in context.items() if k!='reporting_period'}
        result=_numeric(p,ds,ctx,today)
        if result['status']!='answer':return result
        results.append(result)
    def values(result):
        r=result['result']
        return {tuple(row[:-1]):row[-1] for row in r['rows']} if 'rows' in r else {():r['value']}
    before,after=map(values,results);rows=[]
    for key in sorted(set(before)|set(after),key=lambda k:tuple(map(str,k))):
        a=before.get(key);b=after.get(key);change=None if a is None or b is None else Decimal(str(b))-Decimal(str(a))
        pct=None if a in (None,0) or change is None else change/abs(Decimal(str(a)))*100
        rows.append(list(key)+[a,b,change,pct])
    out=answer(dict(columns=groups+['previous_recorded','current_recorded','change','change_percent'],rows=rows),[],ds,today,'Descriptive recorded comparison; percent change undefined for zero/missing baseline',
        comparison_periods=[[str(a),str(b)] for a,b in periods],missing_groups_policy='no matching value is unknown, never silently zero')
    out['sources']=[r for result in results for r in result.get('sources',[])][:100];return out
