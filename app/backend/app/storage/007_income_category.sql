-- Add a usable default only where this feature has never had an income category.
-- Preserve existing categories (including intentionally disabled income categories).
INSERT INTO categories(id,ledger_id,type,enabled,name)
SELECT gen_random_uuid(),l.id,'INCOME',true,
    (SELECT CASE WHEN n=0 THEN '共同收入' ELSE '共同收入（' || n || '）' END
     FROM generate_series(0,(SELECT count(*)::integer FROM categories WHERE ledger_id=l.id)) n
     WHERE NOT EXISTS (SELECT 1 FROM categories c WHERE c.ledger_id=l.id AND
         c.name=CASE WHEN n=0 THEN '共同收入' ELSE '共同收入（' || n || '）' END)
     ORDER BY n LIMIT 1)
FROM ledgers l
WHERE l.status='ACTIVE' AND l.name IS NOT NULL
AND NOT EXISTS (SELECT 1 FROM categories c WHERE c.ledger_id=l.id AND c.type='INCOME');
