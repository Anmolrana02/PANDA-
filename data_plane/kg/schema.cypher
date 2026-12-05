// The knowledge graph's unique keys (spec 06-web E2). Safe to run again.
// Offices are keyed by Gold practice_location_id, or the 'addr:' key for
// reported-only ones. No names, phones or values are ever stored.
CREATE CONSTRAINT provider_npi IF NOT EXISTS FOR (p:Provider) REQUIRE p.npi IS UNIQUE;
CREATE CONSTRAINT office_key IF NOT EXISTS FOR (o:Office) REQUIRE o.key IS UNIQUE;
CREATE CONSTRAINT address_key IF NOT EXISTS FOR (a:Address) REQUIRE a.key IS UNIQUE;
CREATE CONSTRAINT source_id IF NOT EXISTS FOR (s:Source) REQUIRE s.id IS UNIQUE;
