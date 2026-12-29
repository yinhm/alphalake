UPDATE market.corporate_action c SET
 dividend_match=m.reason,dividend_components=m.components,distribution_currency=CASE WHEN c.source='tdx' THEN m.ccy ELSE c.distribution_currency END,
 dividend_artifact_id=m.artifact,dividend_index=m.pos,dividend_status=m.process,dividend_fiscal_year=m.fy,
 announcement_date=m.pub,reported_record_date=m.rec,record_date=CASE WHEN c.source='tdx' THEN m.rec END,
 payable_date=m.paid,record_evidence_id=NULL,transfer_deadline=NULL
 FROM (
 WITH input AS (
 SELECT unnest(from_json_strict(?, '[{"ID":"BIGINT","Artifact":"BIGINT","Position":"INTEGER","ex_date":"VARCHAR","record_date":"VARCHAR","dividend_payable_date":"VARCHAR","pub_date":"VARCHAR","fiscal_year":"VARCHAR","currency":"VARCHAR","statement":"VARCHAR","process":"VARCHAR","dividend_per_share":"DECIMAL(30,12)"}]'),recursive:=true)
 ), parsed AS (
 SELECT ID,Artifact,Position AS pos,nullif(ex_date,'')::DATE AS ex,nullif(record_date,'')::DATE AS rec,
        nullif(dividend_payable_date,'')::DATE AS paid,nullif(pub_date,'')::DATE AS pub,fiscal_year AS fy,process,
        currency,dividend_per_share AS total,len(regexp_extract_all(statement,'Dividend:')) AS n,
        try_cast(regexp_extract(statement,'(?:^|,)(?:Cash|Special) Dividend: ([0-9]+[.][0-9]{2}) CNY Per 10 Shares \(Before Tax\)(?:,|$)',1) AS DECIMAL(30,10)) AS per_ten,
        contains(statement,'Special Dividend:') AS is_special,
        list_distinct(regexp_extract_all(statement,'Dividend: [0-9.]+ ([A-Z]{3}) Per Share',1)) AS currencies,
        try_cast(regexp_extract(statement,'(?:^|,)Cash Dividend: ([0-9]+[.][0-9]{1,12}) [A-Z]{3} Per Share(?:\(|,|$)',1) AS DECIMAL(30,12)) AS cash,
        try_cast(regexp_extract(statement,'(?:^|,)Special Dividend: ([0-9]+[.][0-9]{1,12}) [A-Z]{3} Per Share(?:\(|,|$)',1) AS DECIMAL(30,12)) AS extra
 FROM input WHERE contains(statement,'Dividend:') OR dividend_per_share>0
 ), lines AS (
 SELECT *,if(per_ten IS NULL,coalesce(cash,0)*10,if(is_special,0,per_ten)) AS ordinary,
          if(per_ten IS NULL,coalesce(extra,0)*10,if(is_special,per_ten,0)) AS special,
          coalesce(cash,0)+coalesce(extra,0)-total AS delta
 FROM parsed
 ), terms AS (
 SELECT ID,ex,count(*) AS choices,min(rec) AS rec,min(paid) AS paid,
        CASE WHEN min(fy)=max(fy) THEN min(fy) END AS fy,
        CASE WHEN count(pub)=count(*) AND min(pub)=max(pub) THEN min(pub) END AS pub,
        bool_and(process='Implementation') AS implemented,
        bool_or(pub>ex OR paid<ex OR paid<rec OR NOT regexp_full_match(fy,'[0-9]{4}') OR try_cast(fy AS INTEGER)>year(ex)) AS bad_date,
        -- 同一财年同类分派无法区分更正与多次支付，不按顺序选一条。
        count(rec)=count(*) AND min(rec)=max(rec) AND count(paid)=count(*) AND min(paid)=max(paid)
          AND min(currency)=max(currency) AND count(DISTINCT (Artifact,pos))=count(*)
          AND count(DISTINCT fy) FILTER(ordinary>0)=countif(ordinary>0)
          AND count(DISTINCT fy) FILTER(special>0)=countif(special>0) AS distinct_payments,
        bool_and(total=0 AND currency='' AND per_ten IS NOT NULL AND per_ten>0 AND n=1) AS cn_terms,
        bool_and(currencies=[currency]) AS currency_ok,
        bool_and(total>0 AND per_ten IS NULL AND n=(ordinary>0)::INT+(special>0)::INT AND n>0) AS hk_terms,
        bool_and(delta=0) AS exact_total,
        bool_and(delta IN (0,0.00001,0.00002) AND delta<=n*0.00001) AS truncated_total,
        min(currency) AS currency,sum(ordinary) AS ordinary,sum(special) AS special,sum(per_ten) AS per_ten,
        list(struct_pack(artifact_id:=Artifact,source_index:=pos,fiscal_year:=fy,announcement_date:=pub,
             currency:=if(per_ten IS NULL,currency,'CNY'),ordinary_per_10:=ordinary,special_per_10:=special,
             reported_total_per_10:=if(per_ten IS NULL,total*10,NULL)) ORDER BY Artifact,pos) AS parts
 FROM lines GROUP BY ID,ex
 ), actions AS (
 SELECT *,count(*) over(partition by instrument_id,action_date) AS events FROM market.corporate_action
 WHERE source=? AND instrument_id IN (SELECT unnest(?::BIGINT[])) AND (cash_dividend_per_10>0 OR special_dividend_per_10>0)
 ), checked AS (
 SELECT a.corporate_action_id,t.*,CASE WHEN events>1 OR (choices>1 AND NOT distinct_payments) THEN 'ambiguous'
 WHEN t.ID IS NULL THEN 'no_disclosure'
 WHEN NOT implemented THEN 'not_implemented'
 WHEN bad_date OR (a.source='tdx' AND rec>=ex) OR (a.source='futu' AND rec<ex) THEN 'date_conflict'
 WHEN a.action_type<>'distribution' THEN 'terms_conflict'
 WHEN a.source='tdx' AND a.source_category=1 AND cn_terms THEN
   CASE WHEN per_ten::FLOAT=a.cash_dividend_per_10::FLOAT THEN 'source_precision'
        WHEN round(a.cash_dividend_per_10,2)=per_ten THEN 'rounded_statement'
        -- 仅恢复恰好能编码为该源值的半分边界，按十进制四舍五入。
        WHEN (per_ten-0.005)::DOUBLE::FLOAT::DOUBLE=a.raw_c1
             AND a.raw_c1::DECIMAL(30,10)=a.cash_dividend_per_10 THEN 'float_boundary'
        ELSE 'terms_conflict' END
 WHEN a.source='futu' AND (a.distribution_currency IS DISTINCT FROM 'HKD' OR currency NOT IN ('HKD','USD','CNY') OR NOT currency_ok) THEN 'currency_conflict'
 WHEN a.source='futu' AND hk_terms THEN
   CASE WHEN currency<>'HKD' THEN
          CASE WHEN choices=1 AND rec IS NOT NULL AND paid IS NOT NULL AND exact_total
                 AND (ordinary>0)=(coalesce(a.cash_dividend_per_10,0)>0)
                 AND (special>0)=(coalesce(a.special_dividend_per_10,0)>0) THEN 'cross_currency'
               ELSE 'currency_conflict' END
        WHEN ordinary<>coalesce(a.cash_dividend_per_10,0) OR special<>coalesce(a.special_dividend_per_10,0) THEN 'terms_conflict'
        WHEN exact_total THEN 'exact'
        WHEN truncated_total THEN 'statement_precision'
        ELSE 'source_total_conflict' END
 ELSE 'terms_conflict' END AS reason
 FROM actions a LEFT JOIN terms t ON a.instrument_id=t.ID AND a.action_date=t.ex
 ), result AS (
 SELECT *,reason IN ('source_precision','rounded_statement','float_boundary','exact','statement_precision','cross_currency') AS ok FROM checked
 )
 SELECT corporate_action_id,reason,if(ok,parts,NULL) AS components,
        if(ok,parts[1].artifact_id,NULL) AS artifact,if(ok,parts[1].source_index,NULL) AS pos,
        if(ok,'Implementation',NULL) AS process,if(ok,fy,NULL) AS fy,if(ok,pub,NULL) AS pub,
        if(ok,rec,NULL) AS rec,if(ok,paid,NULL) AS paid,if(ok,'CNY',NULL) AS ccy
 FROM result
 ) m WHERE c.corporate_action_id=m.corporate_action_id
