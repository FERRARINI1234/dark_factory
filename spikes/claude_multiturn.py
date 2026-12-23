import subprocess, json, uuid, time, sys
sid=str(uuid.uuid4())
p=subprocess.Popen(['claude','-p','--input-format','stream-json','--output-format','stream-json','--verbose','--model','claude-haiku-5-5','--session-id',sid,'--strict-mcp-config','--permission-mode','bypassPermissions'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
def send(t): p.stdin.write(json.dumps({"type":"user","message":{"role":"user","content":t}})+"\n"); p.stdin.flush()
out=open('/opt/dark_factory/tests/fixtures/streams/claude_multiturn.jsonl','w')
send("Guarde o número 42. Responda só OK.")
results=0
for line in p.stdout:
    out.write(line); e=json.loads(line)
    if e.get('type')=='result':
        results+=1; print('result',results,e.get('result'),e.get('session_id')==sid, round(e.get('total_cost_usd',0),5))
        if results==1: send("Qual número guardei? Responda só o número.")
        else: break
p.stdin.close(); p.wait(timeout=30); print('rc',p.returncode)
# resume in new process
r=subprocess.run(['claude','-p','--output-format','json','--model','claude-haiku-5-5','--resume',sid,'Repita o número guardado, só ele.'],capture_output=True,text=True,timeout=120)
print('resume:',json.loads(r.stdout).get('result'))
