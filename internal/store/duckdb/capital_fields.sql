INSERT INTO fundamental.field(canonical_field,unit,value_kind,period_basis) VALUES
 ('current_bank_loans_and_overdrafts','report_currency','monetary','instant'),
 ('other_current_loans','report_currency','monetary','instant'),
 ('current_lease_liabilities','report_currency','monetary','instant'),
 ('long_term_bank_loans','report_currency','monetary','instant'),
 ('other_noncurrent_loans','report_currency','monetary','instant'),
 ('convertible_notes_and_bonds','report_currency','monetary','instant'),
 ('issued_debt_instruments','report_currency','monetary','instant'),
 ('fixed_asset_purchase_cash_flow','report_currency','monetary','ytd'),
 ('intangible_asset_purchase_cash_flow','report_currency','monetary','ytd')
ON CONFLICT DO NOTHING;
INSERT INTO fundamental.provider_field(source,provider_field,canonical_field,display_name,unit,value_kind,period_basis,zero_policy,notes)
SELECT 'futu',p.code,p.field,p.label,'report_currency',f.value_kind,f.period_basis,'allow','ordinary corporate reports'
FROM (VALUES ('NORMAL_HK/income/51','net_income_parent_ytd','Net Income to Parent Company'),
             ('NORMAL_HK/balance/110','equity_parent','Stockholders'' Equity'),
 ('NORMAL_HK/balance/3','cash_and_cash_equivalents','Cash and Equivalents'),
 ('NORMAL_HK/balance/69','short_term_borrowings','Short-Term Debt'),
 ('NORMAL_HK/balance/70','current_bank_loans_and_overdrafts','Bank Loans and Overdrafts'),
 ('NORMAL_HK/balance/71','other_current_loans','Other Loans: Current Liabilities'),
 ('NORMAL_HK/balance/72','current_lease_liabilities','Financial Lease Liabilities-Current Liabilities'),
 ('NORMAL_HK/balance/91','long_term_bank_loans','Long-Term Bank Loan'),
 ('NORMAL_HK/balance/92','other_noncurrent_loans','Other Loans: Non-Current Liabilities'),
 ('NORMAL_HK/balance/93','lease_liabilities','Financial Lease Liabilities-Non-Current'),
 ('NORMAL_HK/balance/104','convertible_notes_and_bonds','Convertible Notes and Bonds'),
 ('NORMAL_HK/balance/105','issued_debt_instruments','Issued Debt Instrument'),
 ('NORMAL_HK/income/40','profit_before_tax','Pretax Profit'),
 ('NORMAL_HK/income/43','income_tax_expense','- Taxation'),
 ('NORMAL_HK/cashflow/71','fixed_asset_purchase_cash_flow','Purchase of Fixed Assets'),
 ('NORMAL_HK/cashflow/73','intangible_asset_purchase_cash_flow','Purchase of Intangible Assets')) p(code,field,label)
JOIN fundamental.field f ON f.canonical_field=p.field AND f.value_kind='monetary'
ON CONFLICT DO NOTHING;
