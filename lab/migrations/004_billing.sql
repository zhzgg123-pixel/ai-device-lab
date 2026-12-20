-- Human reconciliations never change the stored model receipt or the original report.
CREATE TABLE IF NOT EXISTS charge_notes (
    id INTEGER PRIMARY KEY,
    call_id TEXT NOT NULL REFERENCES calls(id),
    author TEXT NOT NULL REFERENCES users(id),
    created REAL NOT NULL,
    basis TEXT NOT NULL CHECK(basis IN ('invoice','allocated','unknown')),
    currency TEXT CHECK(currency IN ('CNY','USD','EUR')),
    millionths INTEGER,
    CHECK((basis='unknown' AND millionths IS NULL AND currency IS NULL) OR
          (basis!='unknown' AND millionths IS NOT NULL AND millionths>=0 AND currency IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS ix_charge_call ON charge_notes(call_id,id);
