"""Excel rendering of the exact report-view/account-balances payloads."""
from openpyxl import Workbook
from openpyxl.styles import Font,PatternFill,Alignment

from core.report_language import bilingual, table_title
from scripts.statement_sheets import append_notes, print_layout, wrap_print_text



def _sheet(wb,title,headers,rows):
    ws=wb.create_sheet(title[:31]);ws.append(headers);ws.freeze_panes='B2'
    for cell in ws[1]:cell.font=Font(bold=True);cell.fill=PatternFill('solid',fgColor='E8EEF3')
    for values in rows:ws.append(values)
    for column in ws.columns:
        letter=column[0].column_letter
        ws.column_dimensions[letter].width=min(70,max(16,max(len(str(c.value or '')) for c in column[:40])+2))
    ws.auto_filter.ref=ws.dimensions
    return ws


def _balance_sheet(wb,balances,*,locale="zh-CN"):
    fields=('opening_debit','opening_credit','debit','credit','closing_debit','closing_credit','bridge')
    headers=['科目/明细','科目标识','币种']+['借方','贷方','借方','贷方','借方','贷方','折算调整']*2
    if locale == "en":
        headers = ["Account / detail", "Account ID", "Currency"] + ["Debit", "Credit", "Debit", "Credit", "Debit", "Credit", "Translation"] * 2
    values=[]
    for row in balances['rows']:
        shown=row['display'];native=shown['native'] or {}
        values.append(['  '*row['depth']+row['label'],row['account'],row.get('native_currency') or row['currency']]+
                      [native.get(f) for f in fields]+[shown['cny'][f] for f in fields])
    ws=_sheet(wb,table_title("balances",'科目余额表',locale),headers,values)
    ws.insert_rows(1)
    captions = bilingual(locale, ((0,'期初余额'),(2,'本期发生额'),(4,'期末余额')), ((0,'opening'),(2,'activity'),(4,'closing')))
    for start,prefix in ((4,bilingual(locale,'原币','Native ')),(11,bilingual(locale, balances['currency'], balances['currency'] + ' '))):
        for offset,label in captions:
            col=start+offset;ws.cell(1,col,prefix+label);ws.merge_cells(start_row=1,start_column=col,end_row=1,end_column=col+1)
        ws.cell(1,start+6,prefix+bilingual(locale,'折算调整','translation'))
    for col,label in enumerate(headers[:3],1):
        ws.cell(1,col,label);ws.merge_cells(start_row=1,start_column=col,end_row=2,end_column=col)
    for cell in ws[1]:cell.font=Font(bold=True)
    for row in ws.iter_rows(min_row=3,min_col=4):
        for cell in row:cell.number_format='#,##0.00;[Red](#,##0.00);0.00'
    ws.freeze_panes='D3';ws.auto_filter.ref=f'A2:Q{ws.max_row}'
    return ws


def render_summary(document, months, tables, *, registers, documents=None, locale="zh-CN"):
    from core.contracts.report_export import TABLES
    from scripts.register_sheets import append_sheets

    view, balances, ranged = document.view, document.balances, document.ranged
    wb=Workbook();wb.remove(wb.active);sheets=[];sources=[]
    base = view['currency']
    columns=view['columns'];keys=[c['key'] for c in columns];labels=[c['label'] for c in columns]
    for column in columns:
        if column['month'] in months:
            sources.append(dict(month=column['month'],source='live' if column['source']=='current' else 'as_issued',as_issued=column['archive']))
    for table in tables:
        if table in ('bs','is','cf','equity'):
            rows=view[table+'_rows']
            values=[[r['label']]+[r['cells'][k] for k in keys]+([r['cumulative']] if view['mode']=='range' else []) for r in rows]
            headers = [bilingual(locale, f"项目（{base}）", f"Line item ({base})"), *labels]
            if view["mode"] == "range":
                headers.append(bilingual(locale, "区间累计", "Period total"))
            ws=_sheet(wb,table_title(table,TABLES[table][0],locale),headers,values)
            for index,row in enumerate(rows,2):
                if row['role'] in ('total','subtotal','section','check'):
                    for cell in ws[index]:cell.font=Font(bold=True)
                for cell in ws[index][1:]:cell.number_format='#,##0.00;[Red](#,##0.00);0.00'
            sheets.append(ws.title)
        elif table=='balances':
            sheets.append(_balance_sheet(wb,balances,locale=locale).title)
        elif table=='rates':
            values=[[r['period_label'],r['currency'],r['rate']] for r in view['monthly_rates']]
            headers = bilingual(locale, ["月份", "币种", f"汇率（1单位折{base}）"], ["Period", "Currency", f"Rate ({base} per unit)"])
            ws=_sheet(wb,table_title("rates",'汇率参考',locale),headers,values);sheets.append(ws.title)
        elif table=='journal':
            legacy=view['legacy']
            sections=legacy['journal']['months'] if view['mode']=='range' else [{'m':view['month'],'rows':legacy['journal']}]
            for section in sections:
                data=section['rows']
                journal_columns=[('date','日期'),('voucher','凭证号'),('line','分录行'),('channel','渠道'),
                    ('payee','交易对手'),('narration','摘要'),('cat','科目类别'),('l1','一级科目'),
                    ('l2','二级科目'),('acct','完整科目'),('dr','借方'),('cr','贷方'),('ccy','币种'),('tags','标记')]
                headers=[label for _,label in journal_columns]
                if locale == "en":
                    headers = ["Date", "Voucher", "Entry line", "Channel", "Counterparty", "Description", "Account class",
                               "Account group", "Subaccount", "Full account", "Debit", "Credit", "Currency", "Tags"]
                values=[[r.get(key) for key,_ in journal_columns] for r in data]
                ws=_sheet(wb,table_title("journal",'序时账',locale)+' '+section['m'],headers,values);sheets.append(ws.title)
        elif table=='registers':
            for month in months:
                column=next(c for c in columns if c['month']==month)
                if column['source']=='unavailable':continue
                suffix = ' ' + month if ranged else ''
                sheets+=append_sheets(wb,registers[month],suffix,locale=locale)
                if locale == "en":
                    sheets.append(append_notes(wb,documents[month],month,suffix,locale=locale).title)
    warnings=view['completeness']['issues']+(balances['completeness']['issues'] if balances else [])
    names=bilingual(locale,{'current':'当前账本','as_issued':'发行原值','unavailable':'无比较资料'},
                    {'current':'Current ledger','as_issued':'As issued','unavailable':'Comparatives unavailable'})
    metadata=[[c['month'],names[c['source']],c['archive'],c['as_of'],c['label']] for c in columns]
    if balances:
        metadata.append([bilingual(locale,'余额期间知识水位','Balance statement source'),balances['source'],
                         balances['archive'],balances['as_of'],balances['source_label']])
    metadata += [[bilingual(locale,'说明','Note'),i.get('severity','warning'),i['code'],None,i['message']] for i in warnings]
    metadata.append([bilingual(locale,'试算能力','Workbook calculations'),None,None,None,
                     bilingual(locale,'旧审计底表的原币/汇率试算入口保留；本汇总表为同源报表值，修改导出文件不改账。',
                               'This summary uses the report amounts. Detailed workbooks can model different exchange rates. Editing this file does not change the ledger.')])
    headers = bilingual(locale,['期间','来源/严重性','版本/代码','截至日','说明'],['Period','Source / severity','Version / code','As of','Notes'])
    ws=_sheet(wb,bilingual(locale,'来源与说明','Sources and Notes'),headers,metadata);sheets.append(ws.title)
    if locale == "en":
        for sheet in wb:
            print_layout(sheet)
            if sheet.title == "Sources and Notes":
                wrap_print_text(sheet)
    return wb,sheets,sources
