CREATE TABLE users(
 id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','tester','viewer')),
 password_hash TEXT NOT NULL, created REAL NOT NULL, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE sessions(id TEXT PRIMARY KEY,user TEXT REFERENCES users(id),expires REAL);
CREATE TABLE projects(id TEXT PRIMARY KEY,name TEXT NOT NULL,description TEXT,created REAL,owner TEXT REFERENCES users(id));
CREATE TABLE grants(project TEXT REFERENCES projects(id),user TEXT REFERENCES users(id),PRIMARY KEY(project,user));
CREATE TABLE targets(id TEXT PRIMARY KEY,project TEXT NOT NULL REFERENCES projects(id),name TEXT NOT NULL,
 release TEXT NOT NULL,description TEXT,active INTEGER DEFAULT 1,created REAL,UNIQUE(project,name));
CREATE TABLE knowledge(id TEXT PRIMARY KEY,project TEXT NOT NULL REFERENCES projects(id),ref TEXT NOT NULL,
 title TEXT NOT NULL,category TEXT NOT NULL,origin TEXT NOT NULL,version TEXT NOT NULL,confirmed TEXT NOT NULL,
 applies TEXT NOT NULL,body TEXT NOT NULL,created REAL NOT NULL,author TEXT NOT NULL,revision INTEGER DEFAULT 1,
 supersedes TEXT REFERENCES knowledge(id),UNIQUE(project,ref,revision));
CREATE INDEX ix_kb ON knowledge(project,ref,revision);
CREATE TABLE tasks(
 id TEXT PRIMARY KEY,project TEXT REFERENCES projects(id),target TEXT REFERENCES targets(id),owner TEXT REFERENCES users(id),
 title TEXT NOT NULL,request TEXT NOT NULL,mode TEXT NOT NULL,options TEXT NOT NULL,models TEXT NOT NULL,
 status TEXT NOT NULL,phase TEXT NOT NULL,reason TEXT DEFAULT '',verdict TEXT DEFAULT 'NOT_RUN',
 revision INTEGER DEFAULT 1,round INTEGER DEFAULT 0,created REAL,updated REAL,started REAL,deadline REAL,
 parent TEXT REFERENCES tasks(id),anchor TEXT,context TEXT DEFAULT '[]',no_progress INTEGER DEFAULT 0);
CREATE INDEX ix_tasks ON tasks(project,updated);
CREATE TABLE messages(id INTEGER PRIMARY KEY,task TEXT REFERENCES tasks(id),revision INTEGER,
 role TEXT,content TEXT,created REAL,author TEXT);
CREATE TABLE events(id INTEGER PRIMARY KEY,task TEXT REFERENCES tasks(id),created REAL,type TEXT,title TEXT,detail TEXT,data TEXT);
CREATE INDEX ix_events ON events(task,id);
CREATE TABLE needs(id TEXT PRIMARY KEY,task TEXT REFERENCES tasks(id),revision INTEGER,origin TEXT,
 goal TEXT,expected TEXT,requires TEXT,cases TEXT,missing TEXT,created REAL);
CREATE INDEX ix_needs ON needs(task,revision);
CREATE TABLE plans(id TEXT PRIMARY KEY,task TEXT REFERENCES tasks(id),revision INTEGER,round INTEGER,
 created REAL,origin TEXT,reason TEXT,steps TEXT,model_call TEXT);
CREATE TABLE calls(id TEXT PRIMARY KEY,task TEXT REFERENCES tasks(id),revision INTEGER,round INTEGER,role TEXT,
 model TEXT,via TEXT,state TEXT,started REAL,finished REAL,input_hash TEXT,payload TEXT,
 response TEXT,receipt TEXT,error TEXT,cost REAL,cost_basis TEXT DEFAULT 'unknown');
CREATE INDEX ix_calls ON calls(task,started);
CREATE TABLE nodes(id TEXT PRIMARY KEY,name TEXT,last_seen REAL,state TEXT,stats TEXT,boot TEXT);
CREATE TABLE devices(id TEXT PRIMARY KEY,node TEXT REFERENCES nodes(id),family TEXT,label TEXT,
 state TEXT,last_seen REAL,stats TEXT);
CREATE TABLE jobs(id TEXT PRIMARY KEY,plan TEXT REFERENCES plans(id),task TEXT REFERENCES tasks(id),
 revision INTEGER,round INTEGER,scenario TEXT,device TEXT,reason TEXT,created REAL,
 status TEXT NOT NULL DEFAULT 'queued',ordinal INTEGER,attempt INTEGER DEFAULT 0,
 node TEXT,lease TEXT,expires REAL,started REAL,finished REAL,
 verdict TEXT DEFAULT 'NOT_RUN',summary TEXT DEFAULT '',observed TEXT DEFAULT '{}',validation TEXT DEFAULT '{}',
 safe INTEGER DEFAULT 1,UNIQUE(task,round,revision,scenario,device));
CREATE INDEX ix_jobs ON jobs(task,revision,round);
CREATE UNIQUE INDEX one_active_device ON jobs(device) WHERE status='leased';
CREATE TABLE deliveries(id TEXT PRIMARY KEY,job TEXT REFERENCES jobs(id),attempt INTEGER,node TEXT,
 started REAL,finished REAL,result TEXT,receipt TEXT,UNIQUE(job,attempt));
CREATE TABLE evidence(id TEXT PRIMARY KEY,job TEXT REFERENCES jobs(id),delivery TEXT REFERENCES deliveries(id),
 name TEXT NOT NULL,digest TEXT NOT NULL,size INTEGER,mime TEXT,created REAL,UNIQUE(delivery,name));
CREATE INDEX ix_ev ON evidence(job);
CREATE TABLE reviews(id TEXT PRIMARY KEY,task TEXT REFERENCES tasks(id),revision INTEGER,round INTEGER,
 created REAL,model_call TEXT,observations TEXT,additions TEXT,reason TEXT);
CREATE TABLE reports(id TEXT PRIMARY KEY,task TEXT REFERENCES tasks(id),version INTEGER,created REAL,
 verdict TEXT,body TEXT,UNIQUE(task,version));
CREATE TABLE audit(id INTEGER PRIMARY KEY,at REAL,user TEXT,action TEXT,resource TEXT,detail TEXT);

