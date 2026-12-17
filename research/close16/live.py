import os,sys,json,csv,hashlib,subprocess,re
from datetime import datetime,timezone
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import host_nba as host, injuries as inj
from nba_props import parse_box
from law import *
H,A='16','13'
E='401910129'
tip=datetime.fromisoformat('2026-12-17T02:30:00+00:00')
dest=Path(os.environ['RUNNER_TEMP'])/'result'
def clock():
    t=datetime.now(timezone.utc)
    check(t<tip and t.date()==tip.date(),'outside event window')
    return t.isoformat()
def sha(b):return hashlib.sha256(b).hexdigest()
def write(f,x):(dest/f).write_text(json.dumps(x,indent=1))
def main():
    check(os.environ.get('GITHUB_ACTIONS')=='true','hosted')
    info=dict(start=clock(),revision=os.environ['GITHUB_SHA'],run=os.environ['GITHUB_RUN_ID'],attempt=os.environ['GITHUB_RUN_ATTEMPT'],event=E,status='RED_HOLD',registered=False,market_input=False,units=0,tip=tip.isoformat())
    from backtest import fit
    info["training"]=fit(2026)
    board,info['schedule']=host.fetch(None)
    e,=[e for e in board['events'] if e['id']==E]
    _,ref,status,_=host.identity(e)
    check(ref==(tip,H,A) and status['name']=='STATUS_SCHEDULED','event')
    histories=[];states=[];proof={};signed=defaultdict(dict)
    for tid in (H,A):
        schedule,proof[tid]=host.fetch(tid)
        games=host.previous(tid,schedule,proof[tid],{E:ref},signed)
        seq=sorted(games)[-15:]
        histories.append([(gid,*games[at,gid]) for at,gid in seq])
        def inspect(k):
            at,gid=k
            b,rec=host.fetch(None,gid)
            c=b['header']['competitions'][0]
            teams={str(x['id']) for x in c['competitors']}
            check(teams==set(signed[gid][tid][0][1:]),'opponent')
            played=parse_box(b,gid,datetime.fromisoformat(at),teams)[tid]
            check(sum(r[2] for r in played.values())==games[k][0],'team points')
            pid='3945274' if tid==A else '4594268'
            rec['participant_ids']=sorted(played)
            if pid in played:check(('Luka' if tid==A else 'Edwards') in played[pid][0],'identity')
            check(all(('Edwards' not in person[0] or 'Anthony' not in person[0] or ident=='4594268') for ident,person in played.items()), 'wrong Edwards ID')
            rec.update(player=pid,minutes=played[pid][1] if pid in played else 0,team=tid,at=at)
            proof[tid+'_'+gid]=rec
            return gid,(pid in played)==(tid==A)
        with ThreadPoolExecutor(4) as pool:states.append(dict(pool.map(inspect,seq)))
    pairs,_=host.support(H,A,{t:{(proof[t+'_'+g]['at'],g):(x,y) for g,x,y in seq} for t,seq in zip((H,A),histories)},False)
    info['support']=host.support_hash(pairs)
    check(info['support']=='6f4da3ea04376022cd4d8f7be1ddc6b9169d16b6fec157628f05db6af48addb6','morning history mismatch')
    with (dest/'rows.csv').open('w') as f:
        w=csv.writer(f);w.writerow(['event','team'])
        for event,*teams in inj.GAMES.values():
            for t,_ in teams:w.writerow(['NBA:'+event,t])
    report=inj.run(dest)
    obs={(r['team'],r['player']):r['status'] for r in csv.DictReader(open(dest/'injuries.csv')) if r['event']=='NBA:'+E}
    check(obs['LAL','Luka Doncic']=='Available' and obs['MIN','Anthony Edwards']=='Out','changed designation')
    info.update(inputs=proof,histories=histories,states=states,report=report,cutoff=clock(),seed='PCG64 first 16 hex sha256(event|version), 150000 paired incl first 100000 winner')
    write('inputs.json',info)
    info['input_sha256']=sha((dest/'inputs.json').read_bytes())
    arms={}
    for name in ('original','smooth','conditioned','corrected','scenario'):
        weights=mixture(*histories,states if name in ('conditioned','scenario') else None)
        out=law(weights,name!='original',True,info['training']['factor'] if name in ('corrected','scenario') else 1.)
        p,q=out[:2]
        row=dict(centers=[[e,x,y,w] for (e,x,y),w in weights.items()],margin=p.tolist(),total=q.tolist(),p_home=float(p[M>0].sum()),home_margin=float(p@M),mean_total=float(q@T))
        if len(out)==3:
            joint=out[2]
            seed=int(sha((E+'|close16v1|'+name).encode())[:16],16)
            rng=np.random.Generator(np.random.PCG64(seed))
            i,j=np.unravel_index(rng.choice(joint.size,150000,p=joint.ravel()),joint.shape)
            m,t=M[i],T[j];check((m!=0).all() and (t>=abs(m)).all() and ((m+t)%2==0).all(),'invalid final')
            draws=np.column_stack(((t+m)//2,(t-m)//2)).astype('<u2')
            row.update(seed=seed,draw_sha256=sha(draws.tobytes()),joint_sha256=sha(joint.astype('<f8').tobytes()))
            (dest/(name+'.bin')).write_bytes(draws.tobytes());np.save(dest/(name+'.npy'),joint)
        arms[name]=row
    info.update(arms=arms,finished=clock())
    write('live.json',info)
if __name__=='__main__':main()
