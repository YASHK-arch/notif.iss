#!/usr/bin/env python3
"""Create draft PRs for allowlisted, unassigned GitHub issues."""
import argparse, base64, html, json, os, re, smtplib, sqlite3, ssl, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

BASE=Path(__file__).resolve().parent; API="https://api.github.com"; GROQ="https://api.groq.com/openai/v1/chat/completions"
LIMIT=3; PREFIX="notif-issue-"; STATE=BASE/"state.json"; REPOS=BASE/"repos.txt"
DEFAULT={"hpdang","saksham-sirohi","rachit7168","arnavballincode"}
def log(x): print(f"[{datetime.now():%F %T}] {x}",flush=True)
def iso(d=None): return (d or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
def env():
 p=BASE/".env"
 if p.exists():
  for x in p.read_text().splitlines():
   if "=" in x and not x.lstrip().startswith("#"):
    k,v=x.split("=",1); os.environ.setdefault(k.strip(),v.strip().strip("'\""))
def allow(names=None):
 """Use a repo's names when supplied, otherwise the global/default list."""
 raw=names if names is not None else os.getenv("ALLOWED_ISSUE_AUTHORS",",".join(DEFAULT))
 return {x.strip().lstrip("@").lower() for x in raw if x.strip()} if not isinstance(raw,str) else {x.strip().lstrip("@").lower() for x in raw.split(",") if x.strip()}
def db(path=None):
 c=sqlite3.connect(path or BASE/"watcher.db"); c.row_factory=sqlite3.Row
 c.executescript("CREATE TABLE IF NOT EXISTS repos(name TEXT PRIMARY KEY,last TEXT);CREATE TABLE IF NOT EXISTS jobs(repo TEXT,num INTEGER,status TEXT,pr INTEGER,url TEXT,updated TEXT,PRIMARY KEY(repo,num));")
 return c
def req(method,path,data=None,params=None):
 u=API+path+("?"+urllib.parse.urlencode(params) if params else ""); h={"Accept":"application/vnd.github+json","X-GitHub-Api-Version":"2022-11-28","User-Agent":"notif-iss"}
 if os.getenv("BOT_GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN"): h["Authorization"]="Bearer "+(os.getenv("BOT_GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN"))
 b=json.dumps(data).encode() if data is not None else None
 if b:h["Content-Type"]="application/json"
 try:
  with urllib.request.urlopen(urllib.request.Request(u,b,h,method=method),timeout=90) as r: return json.loads(r.read() or "null")
 except urllib.error.HTTPError as e: raise RuntimeError(f"GitHub {e.code}: {e.read().decode(errors='replace')[:300]}")
def get(path,params=None): return req("GET",path,params=params)
def repo_name(x):
 m=re.search(r"github\.com/([\w.-]+/[\w.-]+)|^([\w.-]+/[\w.-]+)$",x.strip())
 if not m: raise ValueError(f"invalid repo {x}")
 return m.group(1) or m.group(2)
def open_issues(repo,since=None):
 p={"state":"open","sort":"created","direction":"asc","per_page":100};
 if since:p["since"]=since
 return [x for x in get(f"/repos/{repo}/issues",p) if "pull_request" not in x]
def eligible(i,authors=None): return not i.get("assignees") and (i.get("user") or {}).get("login","").lower() in allow(authors)
def live(repo): return [p for p in get(f"/repos/{repo}/pulls",{"state":"open","per_page":100}) if p.get("draft") and p.get("head",{}).get("ref","").startswith(PREFIX)]
def mail(subject,text,body=None):
 host=os.getenv("SMTP_HOST","smtp.gmail.com"); port=int(os.getenv("SMTP_PORT","587")); user=os.getenv("SMTP_USER",""); pw=os.getenv("SMTP_PASSWORD",""); to=os.getenv("MAIL_TO","")
 if not(user and pw and to): raise RuntimeError("SMTP_USER, SMTP_PASSWORD, MAIL_TO required")
 m=EmailMessage(); m["Subject"]=subject;m["From"]=os.getenv("MAIL_FROM") or user;m["To"]=to;m.set_content(text)
 if body:m.add_alternative(body,subtype="html")
 with (smtplib.SMTP_SSL(host,port,context=ssl.create_default_context()) if port==465 else smtplib.SMTP(host,port)) as s:
  if port!=465:s.starttls(context=ssl.create_default_context())
  s.login(user,pw);s.send_message(m)
def groq(payload):
 key=os.getenv("GROQ_API_KEY");
 if not key:raise RuntimeError("GROQ_API_KEY required")
 sys="Return strict JSON: {summary:string,body:string,changes:[{path:string,content:string}]}. Implement only the issue. Never return a binary, secret, lockfile, or markdown fences. Return changes:[] if not safely solvable."
 data={"model":os.getenv("GROQ_MODEL","openai/gpt-oss-120b"),"temperature":.1,"response_format":{"type":"json_object"},"messages":[{"role":"system","content":sys},{"role":"user","content":json.dumps(payload)}]}
 r=urllib.request.Request(GROQ,data=json.dumps(data).encode(),headers={"Authorization":"Bearer "+key,"Content-Type":"application/json"},method="POST")
 try:
  with urllib.request.urlopen(r,timeout=120) as x:return json.loads(json.load(x)["choices"][0]["message"]["content"])
 except Exception as e:raise RuntimeError(f"Groq failed: {e}")
def context(repo,issue):
 info=get(f"/repos/{repo}"); branch=info["default_branch"]; tree=get(f"/repos/{repo}/git/trees/{branch}",{"recursive":"1"}).get("tree",[]); files={}; total=0
 for x in tree:
  p=x.get("path","")
  if x.get("type")!="blob" or x.get("size",0)>30000 or not re.search(r"\.(py|js|ts|tsx|java|go|rs|rb|php|json|ya?ml|md)$",p,re.I):continue
  try:
   c=base64.b64decode(get(f"/repos/{repo}/contents/{urllib.parse.quote(p,safe='/')}",{"ref":branch}).get("content","")).decode("utf8","replace")[:12000];files[p]=c;total+=len(c)
   if len(files)>=12 or total>70000:break
  except Exception:pass
 return branch,{"repository":{"name":repo,"description":info.get("description"),"default_branch":branch},"issue":{"number":issue["number"],"title":issue["title"],"body":issue.get("body"),"url":issue["html_url"]},"files":files}
def safe(p): return isinstance(p,str) and p and not p.startswith(("/","\\")) and ".." not in Path(p).parts and "\\" not in p
def fork_for(upstream):
 """Return the authenticated user's fork, creating it when needed."""
 me=get("/user")["login"]; name=upstream.rsplit("/",1)[1]; fork=f"{me}/{name}"
 try:
  info=get(f"/repos/{fork}")
  if (info.get("parent") or {}).get("full_name","").lower()!=upstream.lower(): raise RuntimeError(f"{fork} exists but is not a fork of {upstream}")
 except RuntimeError as err:
  if "GitHub 404" not in str(err): raise
  req("POST",f"/repos/{upstream}/forks",{})
  # Fork creation is asynchronous; wait briefly for GitHub to expose it.
  for _ in range(12):
   time.sleep(5)
   try: info=get(f"/repos/{fork}"); break
   except RuntimeError: info=None
  if not info: raise RuntimeError(f"Fork {fork} was not ready after one minute")
 try: req("POST",f"/repos/{fork}/merge-upstream",{"branch":info["default_branch"]})
 except RuntimeError: pass # A brand-new fork is already current; sync may be unavailable.
 return fork,me
def draft(repo,issue):
 base,payload=context(repo,issue); out=groq(payload); changes=out.get("changes",[]) if isinstance(out,dict) else []
 if not changes or len(changes)>12:raise RuntimeError("Groq supplied no safe change set")
 fork,owner=fork_for(repo); parent=get(f"/repos/{fork}/git/ref/heads/{base}")["object"]["sha"]; base_tree=get(f"/repos/{fork}/git/commits/{parent}")["tree"]["sha"]; entries=[]
 for x in changes:
  p,c=x.get("path"),x.get("content")
  if not safe(p) or not isinstance(c,str) or len(c.encode())>100000:raise RuntimeError("unsafe generated file")
  entries.append({"path":p,"mode":"100644","type":"blob","sha":req("POST",f"/repos/{fork}/git/blobs",{"content":c,"encoding":"utf-8"})["sha"]})
 tree=req("POST",f"/repos/{fork}/git/trees",{"base_tree":base_tree,"tree":entries}); title=str(out.get("summary") or f"Fix #{issue['number']}: {issue['title']}")[:180]; commit=req("POST",f"/repos/{fork}/git/commits",{"message":title,"tree":tree["sha"],"parents":[parent]}); branch=f"{PREFIX}{issue['number']}-{int(time.time())}"
 req("POST",f"/repos/{fork}/git/refs",{"ref":"refs/heads/"+branch,"sha":commit["sha"]}); body=str(out.get("body") or "Automated initial implementation for review.")+f"\n\nCloses #{issue['number']}\n\n_Generated by notif.iss; review carefully._"
 return req("POST",f"/repos/{repo}/pulls",{"title":title,"head":f"{owner}:{branch}","base":base,"body":body,"draft":True})
def putjob(c,r,i,status,pr=None):
 c.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?) ON CONFLICT(repo,num) DO UPDATE SET status=excluded.status,pr=excluded.pr,url=excluded.url,updated=excluded.updated",(r,i["number"],status,pr.get("number") if pr else None,pr.get("html_url") if pr else None,iso()));c.commit()
def check(c,r,dry=False,authors=None):
 row=c.execute("SELECT last FROM repos WHERE name=?",(r,)).fetchone(); since=iso(datetime.strptime(row["last"],"%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)-timedelta(seconds=120)) if row and row["last"] else None; issues=open_issues(r,since)
 for i in issues:
  if not c.execute("SELECT 1 FROM jobs WHERE repo=? AND num=?",(r,i["number"])).fetchone():putjob(c,r,i,"pending" if eligible(i,authors) else "skipped")
 cap=LIMIT-len(live(r)); n=0
 for j in c.execute("SELECT num FROM jobs WHERE repo=? AND status='pending' ORDER BY num",(r,)):
  if cap<=0:log(f"  {r}: at its 3-draft limit; remaining jobs queued");break
  i=next((x for x in issues if x["number"]==j["num"]),None)
  if not i:continue
  if dry:log(f"[dry-run] would create draft PR for {r}#{j['num']}");cap-=1;n+=1;continue
  try:
   pr=draft(r,i);putjob(c,r,i,"opened",pr);cap-=1;n+=1;log(f"  opened {pr['html_url']}")
   try:mail(f"Draft PR ready: {r} #{pr['number']}",f"Review draft PR for issue #{i['number']}: {pr['html_url']}",f'<p>Review <a href="{html.escape(pr["html_url"])}">draft PR #{pr["number"]}</a> for {html.escape(r)}.</p>')
   except Exception as e:log(f"  PR opened but email failed: {e}")
  except Exception as e:log(f"  {r}#{j['num']} remains queued: {e}")
 if not dry:c.execute("UPDATE repos SET last=? WHERE name=?",(iso(),r));c.commit()
 return n
def load(c):
 if not STATE.exists():return
 x=json.loads(STATE.read_text() or "{}")
 if x.get("version")!=2:return
 for r,last in x.get("repos",{}).items():c.execute("INSERT OR IGNORE INTO repos VALUES(?,?)",(r,last))
 for r,js in x.get("jobs",{}).items():
  for j in js:c.execute("INSERT OR REPLACE INTO jobs VALUES(?,?,?,?,?,?)",(r,j["num"],j["status"],j.get("pr"),j.get("url"),j["updated"]))
 c.commit()
def save(c):
 x={"version":2,"repos":{z["name"]:z["last"] for z in c.execute("SELECT * FROM repos")},"jobs":{}}
 for j in c.execute("SELECT * FROM jobs ORDER BY repo,num"):x["jobs"].setdefault(j["repo"],[]).append(dict(j))
 STATE.write_text(json.dumps(x,indent=2)+"\n")
def repo_rules():
 """Parse `owner/repo @person ...`; no people means the global/default list."""
 rules={}
 for line in REPOS.read_text().splitlines():
  fields=line.split("#",1)[0].split()
  if fields: rules[repo_name(fields[0])]=[x for x in fields[1:] if x.startswith("@")]
 return rules
def cloud(dry=False):
 c=db(":memory:");load(c); rules=repo_rules(); wanted=set(rules)
 for r in wanted:
  if not c.execute("SELECT 1 FROM repos WHERE name=?",(r,)).fetchone():c.execute("INSERT INTO repos VALUES(?,?)",(r,iso()))
 for r in list(c.execute("SELECT name FROM repos")):
  if r["name"] not in wanted:c.execute("DELETE FROM repos WHERE name=?",(r["name"],));c.execute("DELETE FROM jobs WHERE repo=?",(r["name"],))
 c.commit(); total=sum(check(c,r,dry,rules[r] or None) for r in wanted);save(c);log(f"Pass complete: {total} draft PR(s) opened.")
def main():
 env();p=argparse.ArgumentParser();s=p.add_subparsers(dest="cmd",required=True);s.add_parser("cloud").add_argument("--dry-run",action="store_true");s.add_parser("check").add_argument("--dry-run",action="store_true");w=s.add_parser("watch");w.add_argument("--interval",type=int,default=300);a=p.parse_args()
 if a.cmd=="cloud":cloud(a.dry_run)
 elif a.cmd=="check":
  c=db();[check(c,r["name"],a.dry_run) for r in c.execute("SELECT name FROM repos")]
 else:
  while True:cloud();time.sleep(a.interval)
if __name__=="__main__":main()
