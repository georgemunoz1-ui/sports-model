"""Uncalibrated goalie scenario sensitivity; never an availability-conditioned production fit."""
import math
from itertools import product
from models.common import discrete_research as D

MODEL_ID="nhl.team_history_goalie_mix.v1.hypothetical.research"
STATUS_PROBABILITIES={"CONFIRMED":0.70,"GAME_TIME_DECISION":0.50,"BACKUP":0.10}
ASSUMED_GOALS=0.35

def _shift(parent, delta, *, cutoff, event_id, scenario):
    support,mass=D.validate(parent)
    if parent["league"]!="nhl" or parent["product"]!="margin" or parent["settlement"]!="FULL_GAME_OT_SO_PLUS_ONE":
        raise ValueError("PARENT_SCOPE")
    if parent["provenance"].get("event_id")!=event_id or parent["provenance"].get("cutoff")!=cutoff:
        raise ValueError("PARENT_EVENT_CLOCK")
    # Linear interpolation on legal nonzero integer full-game margin support.
    # This preserves each shifted mean without rounding away 0.35 or emitting ties.
    xs,ps=[],[]
    for x,p in zip(support,mass):
        z=float(x)+delta
        lo,hi=math.floor(z),math.ceil(z)
        if lo==0:lo=-1
        if hi==0:hi=1
        if lo==hi:xs.append(lo);ps.append(float(p))
        else:
            frac=(z-lo)/(hi-lo)
            xs.extend((lo,hi));ps.extend((float(p)*(1-frac),float(p)*frac))
    return D.make_distribution(xs,ps,league="nhl",product="margin",settlement=parent["settlement"],
        model_id=MODEL_ID+"."+scenario,
        provenance={"event_id":event_id,"cutoff":cutoff,"parent_distribution_sha256":parent["distribution_sha256"],
                    "hypothetical_margin_shift_goals":delta,"assumption":"UNFITTED_GOALIE_EFFECT"})

def hypothetical_mixture(parent, *, event_id, cutoff, home, away):
    """One designated candidate and one alternative per team. User-specified
    status values are binary candidate-vs-alternative priors, NOT probabilities
    normalized across three mutually exclusive labels. Joint independence is
    an explicit unvalidated sensitivity assumption. Missing evidence refuses.
    """
    if home["team_id"]==away["team_id"]:raise ValueError("TEAM_IDENTITY")
    all_ids=[]
    options=[]
    for side,r in (("home",home),("away",away)):
        if r["event_id"]!=event_id or r["side"]!=side:raise ValueError("GOALIE_EVENT_BINDING")
        if not r["candidate_id"] or not r["alternative_id"] or r["candidate_id"]==r["alternative_id"]:
            raise ValueError("GOALIE_IDENTITY")
        if not D.stamp(r["observed_at_utc"])<=D.stamp(r["retrieved_at_utc"])<=D.stamp(cutoff):
            raise ValueError("GOALIE_FUTURE_SOURCE")
        D.source_hash(r["source_sha256"])
        p=STATUS_PROBABILITIES[r["status"]]
        all_ids.extend([r["candidate_id"],r["alternative_id"]])
        options.append(((r["candidate_id"],p,ASSUMED_GOALS),(r["alternative_id"],1-p,-ASSUMED_GOALS)))
    if len(set(all_ids))!=4:raise ValueError("DUPLICATE_GOALIE_ID")
    rows=[]
    joint_source=D.digest({"home":home["source_sha256"],"away":away["source_sha256"],"home_observation":home,"away_observation":away})
    observed=max((r["observed_at_utc"] for r in (home,away)),key=D.stamp)
    retrieved=max((r["retrieved_at_utc"] for r in (home,away)),key=D.stamp)
    for i,(h,a) in enumerate(product(*options)):
        sid="s"+str(i)
        law=_shift(parent,h[2]-a[2],cutoff=cutoff,event_id=event_id,scenario=sid)
        rows.append(dict(scenario_id=sid,source_sha256=joint_source,observed_at_utc=observed,retrieved_at_utc=retrieved,
                         weight=h[1]*a[1],distribution=law,home_goalie=h[0],away_goalie=a[0]))
    mix=D.mix(rows,cutoff=cutoff,model_id=MODEL_ID)
    x,p=D.validate(mix)
    return {"schema":"nhl.goalie_margin_sensitivity.v1","model_id":MODEL_ID,
            "distribution":mix,"scenario_details":[{k:v for k,v in r.items() if k!="distribution"}|{"distribution_sha256":r["distribution"]["distribution_sha256"]} for r in rows],
            "mean_margin":float(x@p),"margin_implied_home_win":float(p[x>0].sum()),
            "flags":["HYPOTHETICAL_STATUS_PRIORS","UNFITTED_GOALIE_EFFECT","INDEPENDENT_TEAM_STARTER_ASSUMPTION","NO_TOTAL_OR_JOINT_SCORE_MODEL"],
            "promotion_eligible":False,"registration_eligible":False,"action_authority":False}
