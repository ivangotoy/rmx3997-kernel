#!/usr/bin/python3
"""Controlled child groups only; no real memory pressure or swap changes."""
import argparse,importlib.util,json,pathlib,subprocess,sys
p=argparse.ArgumentParser();p.add_argument('--output',required=True);a=p.parse_args();root=pathlib.Path(a.output);root.mkdir(exist_ok=False)
spec=importlib.util.spec_from_file_location('guard',pathlib.Path(__file__).with_name('resource-guard.py'));guard=importlib.util.module_from_spec(spec);spec.loader.exec_module(guard)
results={}
for leader_code in [0,7]:
 name='leader-'+str(leader_code);pidfile=root/(name+'.pid')
 program='import os,time,pathlib; p=os.fork(); (time.sleep(30) if p==0 else (pathlib.Path('+repr(str(pidfile))+').write_text(str(p)),os._exit('+str(leader_code)+')))'
 code=guard.guarded([sys.executable,'-c',program],root/(name+'.log'),root/(name+'.json'))
 # A command that exits with live descendants is aborted (125), whatever its own code.
 record=json.loads((root/(name+'.json')).read_text())
 assert code==125 and record['reason']=='command exited with live descendants',(code,record['reason'])
 child=int(pidfile.read_text());stat=pathlib.Path('/proc')/str(child)/'stat'
 assert not stat.exists() or stat.read_text().split()[2]=='Z','orphan child alive'
 results[name]='PASS parent exit with live child aborts and kills the child'
for leader_code in [0,7]:
 name='clean-'+str(leader_code)
 code=guard.guarded([sys.executable,'-c','import os; os._exit(%d)'%leader_code],root/(name+'.log'),root/(name+'.json'))
 record=json.loads((root/(name+'.json')).read_text())
 assert code==leader_code and record['reason']=='completed',(code,record['reason'])
 results[name]='PASS exit code passed through'
# Abort paths through the real supervisor: injected telemetry, never real pressure.
rg=guard.resource_guard;GiB=1024*1024
def samples(*seq):
 it=iter(seq)
 def telemetry():
  v=next(it,seq[-1])
  if isinstance(v,Exception):raise v
  return v
 return telemetry
ok={'MemAvailable':8*GiB,'SwapTotal':8*GiB,'SwapFree':8*GiB}
cases={'pressure-memavailable':(samples(*[ok]*10,dict(ok,MemAvailable=2*GiB)),21600,'MemAvailable below 3 GiB'),
 'pressure-swapfree':(samples(*[ok]*10,dict(ok,SwapFree=3*GiB)),21600,'SwapFree below 4 GiB'),
 'telemetry-failure':(samples(*[ok]*10,ValueError('missing memory telemetry')),21600,'telemetry failure: missing memory telemetry'),
 'timeout':(samples(ok),0.5,'timeout')}
for name,(telemetry,timeout,reason) in cases.items():
 pidfile=root/(name+'.pid')
 report=rg.supervise([sys.executable,'-c','import os,pathlib,time; pathlib.Path('+repr(str(pidfile))+').write_text(str(os.getpid())); time.sleep(30)'],timeout=timeout,telemetry=telemetry)
 assert report['aborted'] and report['reason']==reason and report['returncode']==125 and not report['unreaped_pids'],(name,report)
 assert report['elapsed_seconds']<10,(name,report['elapsed_seconds'])
 child=int(pidfile.read_text());stat=pathlib.Path('/proc')/str(child)/'stat'
 assert not stat.exists() or stat.read_text().split()[2]=='Z','supervised child alive after abort'
 results[name]='PASS '+reason+' aborts and kills the running command'
report=rg.supervise([sys.executable,'-c','pass'],telemetry=samples(dict(ok,MemAvailable=2*GiB)))
assert report['aborted'] and report['reason']=='MemAvailable below 3 GiB' and report['minimum_available_kib']==2*GiB,report
results['pressure-before-start']='PASS low memory before start never runs the command'
# build.sh's form: resource-guard.py --log --result -- sandbox.sh ... -- make ...: the command keeps its own --
log,res=root/'cli.log',root/'cli.json'
r=subprocess.run([sys.executable,'-I',str(pathlib.Path(__file__).with_name('resource-guard.py')),'--log',str(log),'--result',str(res),'--','sh','-c','printf "%s|" "$@"','sh','--','make','-s'])
rec=json.loads(res.read_text())
assert r.returncode==0 and rec['exit_code']==0 and rec['argv']==['sh','-c','printf "%s|" "$@"','sh','--','make','-s'],rec
assert log.read_bytes().startswith(b'--|make|-s|'),log.read_bytes()
results['cli-inner-separator']='PASS a -- inside the guarded command reaches the command'
(root/'results.json').write_text(json.dumps(results,indent=2)+'\n');print(results)
