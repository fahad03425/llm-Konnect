"""Source facts shared by relational and file adapters, independent of wording.

This is prerequisite coverage, not an accuracy or full capability guarantee.
Operation-specific units, temporal policies and business definitions still apply.
"""
REQUIREMENTS={
    'invoice_amount':{'headers':('id','date','amount')},
    'sales_line_amount':{'lines':('id','invoice_id','amount'),'headers':('id','date')},
    'sold_quantity':{'lines':('id','invoice_id','quantity','unit'),'headers':('id','date')},
    'purchase_amount':{'purchase_headers':('id','date','amount')},
    'customer_balance':{'customers':('id','balance')},
    'supplier_balance':{'suppliers':('id','balance')},
    'invoice_count':{'headers':('id','date')},
    'customer_count':{'headers':('id','date','customer_id')},
    'cost_amount':{'lines':('id','invoice_id','cost_amount'),'headers':('id','date')},
    'profit':{'lines':('id','invoice_id','amount','cost_amount'),'headers':('id','date')},
    'expiry_batches':{'batches':('id','product_id','quantity','expiry'),'products':('id','name','unit')},
    'stock_value':{'batches':('id','product_id','quantity','purchase_price'),'products':('id','name','unit')},
}
ALTERNATIVES={
    'stock_quantity':[{'products':('id','name','unit','stock')},
                      {'batches':('id','product_id','quantity'),'products':('id','name','unit')}],
}


def assess_source(relations,policies=None):
    coverage={}
    for role,rows in relations.items():
        fields={field for row in rows for field in row}
        coverage[role]=dict(rows=len(rows),fields={field:dict(non_null=sum(row.get(field) is not None for row in rows),
            missing=sum(row.get(field) is None for row in rows)) for field in sorted(fields) if field not in {'source_file','source_row'}})
    metrics={}
    def inspect_requirements(requirements):
        issues=[]
        for role,fields in requirements.items():
            if role not in relations:
                issues.append(dict(role=role,reason='relation_not_selected_or_mapped'));continue
            rows=relations[role]
            if not rows:
                issues.append(dict(role=role,reason='empty_relation_no_value_evidence'));continue
            for field in fields:
                missing=sum(row.get(field) is None for row in rows)
                if missing:issues.append(dict(role=role,field=field,reason='incomplete_values',missing=missing))
        return issues
    for metric,requirements in REQUIREMENTS.items():
        issues=inspect_requirements(requirements)
        if metric=='stock_value' and (policies or {}).get('stock_price_basis') not in {'same_native_unit','main_unit_with_sub_items'}:
            issues.append(dict(role='source_policy',field='stock_price_basis',reason='unit_price_relationship_unverified'))
        metrics[metric]=dict(status='missing_prerequisites' if issues else 'prerequisites_present',issues=issues)
        if metric in {'profit','cost_amount'}:metrics[metric]['basis']='recorded_historical_line_cost_only'
        if metric=='stock_value':metrics[metric]['basis']='recorded_purchase_price_stock_value'
    for metric,alternatives in ALTERNATIVES.items():
        checked=[inspect_requirements(requirements) for requirements in alternatives]
        issues=min(checked,key=len)
        metrics[metric]=dict(status='missing_prerequisites' if issues else 'prerequisites_present',issues=issues,
                             alternative_issues=checked)
    return dict(version=1,scope='selected_recorded_relations',coverage=coverage,metrics=metrics,
                qualification='Coverage only; joins, units, filters and business definitions require separate validation')
