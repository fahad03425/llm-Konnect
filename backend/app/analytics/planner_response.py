"""Render executor decisions without inventing a new action or calculation."""
QUESTIONS = {
    'purchase_definition': (
        'Purchase se kya murad hai?\n'
        '1) Source mein recorded purchase total aur us ki purchase date\n'
        '2) Received stock ki value\n'
        '3) Supplier payments\n'
        'Option ka number (1, 2 ya 3) dein.'
    ),
    'product_sales_definition': (
        'Product sales se kya murad hai?\n'
        '1) Har product ki biki hui quantity (packs aur units)\n'
        '2) Har product ki total sales raqam (revenue)\n'
        'Option ka number (1 ya 2) dein.'
    ),
    'sales_definition': (
        'Sales se kya murad hai?\n'
        '1) Invoices ki total raqam (Grand Total)\n'
        '2) Sales lines ki total raqam (Sub Total)\n'
        'Option ka number (1 ya 2) dein.'
    ),
    'selection_scope': 'Tamam selected records chahiye ya ek specific date range? Selection confirm karein.',
    'inventory_grain': 'Inventory rows, distinct product identifiers, ya batches chahiye?',
    'time': 'Kis date range ka hisaab chahiye? (Misal: aaj, kal, is mahine, pichlay 30 din, ya tamam selected records)',
    'year': 'Is tareekh ya mahine ka saal kya hai?',
    'unit': 'Quantity kis unit mein chahiye: tablets, packs, ya koi aur unit?',
    'threshold': 'Low stock ki numeric limit kya hai?',
    'time_boundary': 'Near expiry ke liye kitne din ka interval chahiye? (Misal: 30 din, 60 din, 90 din)',
    'entity': 'Kis product, customer ya supplier ki baat ho rahi hai? Naam ya ID batayein.',
    'metric': 'Kis cheez ka report chahiye: raqam, tadaad, stock ya koi aur measure?',
    'definition': 'Is calculation ki business definition confirm karein.',
    'classification': 'Records ko kis category se group ya filter karna hai?',
}


QUESTIONS_EN = {
    'purchase_definition': (
        'How would you like to calculate purchases?\n'
        '1) Recorded purchase total by purchase date\n'
        '2) Received stock value\n'
        '3) Supplier payments\n'
        'Please reply with 1, 2, or 3.'
    ),
    'product_sales_definition': (
        'What would you like to see for product sales?\n'
        '1) Sold quantity of each product (packs and units)\n'
        '2) Total sales revenue of each product\n'
        'Please reply with 1 or 2.'
    ),
    'sales_definition': (
        'How would you like to calculate total sales?\n'
        '1) Total invoice amount (Grand Total)\n'
        '2) Total sales line items amount (Sub Total)\n'
        'Please reply with 1 or 2.'
    ),
    'selection_scope': 'Do you want to include all selected records or a specific date range?',
    'inventory_grain': 'Would you like to view inventory rows, unique products, or batches?',
    'time': 'Which time period would you like to check? (e.g., today, yesterday, this month, last 30 days, or all records)',
    'year': 'Which year should be used for this date or month?',
    'unit': 'Which unit would you like to filter by (e.g., tablets, packs, bottles)?',
    'threshold': 'What numeric threshold should be used for low stock?',
    'time_boundary': 'How many days ahead should be checked for near-expiry items? (e.g., 30 days, 60 days, 90 days)',
    'entity': 'Which specific product, customer, or supplier are you looking for?',
    'metric': 'Which measure do you need: sales amount, quantity, invoice count, or stock?',
    'definition': 'Please clarify how you would like this metric calculated.',
    'classification': 'Which category or grouping should be applied to the records?',
}


REASON_MESSAGES_EN = {
    'scope': 'This question asks about external or market-wide data outside your pharmacy database.',
    'metric_not_supported_by_executor': 'This specific metric or calculation is not yet supported for the selected data source.',
    'select_registered_Asaan_sales_source': 'Please select a valid sales database or table in Data Scope to run this query.',
    'select_mapped_database_and_tables': 'Please select the relevant database tables in Data Scope to run this calculation.',
    'select_sales_invoice_table': 'Sales invoice table is not included in the current Data Scope.',
    'select_sales_line_tables': 'Sales line-item tables are not included in the current Data Scope.',
    'select_purchase_order_table': 'Purchase order table is not included in the current Data Scope.',
    'source_table_empty': 'The selected table contains no records.',
}

REASON_MESSAGES_UR = {
    'scope': 'Yeh sawal aap ke pharmacy database se bahar (market ya external data) ke mutabiq hai.',
    'metric_not_supported_by_executor': 'Selected data source mein yeh specific metric abhi supported nahin hai.',
    'select_registered_Asaan_sales_source': 'Is hisaab ke liye Data Scope mein relevant database ya table select karein.',
    'select_mapped_database_and_tables': 'Is calculation ke liye Data Scope mein mutalliqah tables select karein.',
    'select_sales_invoice_table': 'Data Scope mein sales invoice table shamil nahin hai.',
    'select_sales_line_tables': 'Data Scope mein sales line tables shamil nahin hain.',
    'select_purchase_order_table': 'Data Scope mein purchase order table shamil nahin hai.',
    'source_table_empty': 'Selected table mein koi records maujood nahin hain.',
}


def response(execution, language='ur'):
    status=execution['status'];reasons=list(execution.get('reasons',[]))
    output=dict(action=status,reasons=reasons)
    questions_map = QUESTIONS_EN if language == 'en' else QUESTIONS
    reason_map = REASON_MESSAGES_EN if language == 'en' else REASON_MESSAGES_UR
    if status=='answer':
        output.update(result=execution['result'],source_ids=execution.get('source_ids',[]),
                      provenance=execution.get('provenance',{}))
    elif status=='clarify':
        default_q = ('Please specify: ' if language == 'en' else 'Wazahat karein: ')
        output['questions']=[dict(requirement=reason,question=questions_map.get(reason, default_q + reason.replace('_', ' '))) for reason in reasons]
    elif status=='unsupported':
        custom = [reason_map[r] for r in reasons if r in reason_map]
        if custom:
            output['message'] = ' '.join(custom)
        else:
            output['message']='The selected data source does not support this calculation.' if language == 'en' else 'Selected data source is calculation ko support nahin karta.'
    elif status=='unavailable':
        custom = [reason_map[r] for r in reasons if r in reason_map]
        if custom:
            output['message'] = ' '.join(custom)
        else:
            output['message']='Required records are not available in the selected data source.' if language == 'en' else 'Selected source mein required records available nahin hain.'
    elif status=='replan_required':
        output['message']='The requested filter or grouping conflicts with the query plan. Please rephrase your question.' if language == 'en' else 'Selected scope ya filter mein conflict hai. Sawal dobara wazeh likhein.'
    else:
        output['message']='Could not complete the calculation due to invalid or missing source values.' if language == 'en' else 'Source data mein kami ki wajah se calculation mukammal nahin ho saki.'
    return output


