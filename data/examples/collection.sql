-- Synthetic source for the local demo. Use these column names for read-only views.
CREATE TABLE psi_control(domain TEXT, day TEXT, currency TEXT, active_accounts INTEGER, mrr_cents INTEGER, event_count INTEGER);
CREATE TABLE psi_accounts(day TEXT, account_id TEXT, mrr_cents INTEGER);
CREATE TABLE psi_events(event_id TEXT, occurred_at TEXT, actor_id TEXT, account_id TEXT, kind TEXT, feature TEXT);
CREATE TABLE psi_reviews(review_id TEXT, day TEXT, account_id TEXT, stars INTEGER, body TEXT);

CREATE TEMP TABLE seq AS WITH RECURSIVE n(i) AS
  (VALUES(0) UNION ALL SELECT i+1 FROM n WHERE i<99) SELECT i FROM n;
INSERT INTO psi_control VALUES
  ('demo.example.org','2026-01-31','USD',10,28000,0),
  ('demo.example.org','2026-02-28','USD',10,26000,140),
  ('demo.example.org','2026-03-31','USD',9,17000,143);
INSERT INTO psi_accounts SELECT '2026-01-31','a'||i, CASE WHEN i<4 THEN 4000 ELSE 2000 END FROM seq WHERE i<10;
INSERT INTO psi_accounts SELECT '2026-02-28','a'||i, CASE WHEN i<4 THEN 4000 ELSE 2000 END FROM seq WHERE i BETWEEN 1 AND 10;
INSERT INTO psi_accounts SELECT '2026-03-31','a'||i, CASE WHEN i=4 THEN 1000 ELSE 2000 END FROM seq WHERE i BETWEEN 4 AND 12;

WITH months(m) AS (VALUES('02'),('03')),
stages(kind,d,n) AS (VALUES('visit','01',100),('signup','02',20),('activated','03',10),('paid','04',1))
INSERT INTO psi_events SELECT m||kind||i, '2026-'||m||'-'||d||'T09:00:00Z',
  'prospect'||m||i, NULL, kind, NULL FROM seq,months,stages WHERE i<n OR (m='03' AND kind='paid' AND i=1);
INSERT INTO psi_events SELECT 'used-feb'||i,'2026-02-06T09:00:00Z','u'||i,'a'||i,'feature_used','export' FROM seq WHERE i BETWEEN 1 AND 9;
INSERT INTO psi_events SELECT 'used-mar'||i,'2026-03-06T09:00:00Z','u'||i,'a'||i,'feature_used','export' FROM seq WHERE i BETWEEN 4 AND 9;
INSERT INTO psi_events SELECT 'error'||i,'2026-03-06T09:00:00Z','u'||i,'a'||i,'feature_error','export' FROM seq WHERE i BETWEEN 1 AND 3;
INSERT INTO psi_events SELECT 'liked'||i,'2026-03-07T09:00:00Z','u'||i,'a'||i,'feature_liked','dashboard' FROM seq WHERE i IN (4,5);
INSERT INTO psi_reviews VALUES
  ('r1','2026-03-08','a1',3,'We canceled because exports crash.'),
  ('r2','2026-03-09','a2',1,'The export is broken.'),
  ('r3','2026-03-10','a4',2,'Too expensive for one person.'),
  ('r4','2026-03-11','a5',5,'I like the dashboard.');
