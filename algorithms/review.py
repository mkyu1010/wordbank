from statistics import median
from .fsrs import *
def latency_factor(seconds, history, g):
    valid=[x for x in history if .3<=x<=60]
    if g<3 or len(valid)<5 or not .3<=seconds<=60: return 1.0
    ratio=seconds/median(valid)
    if ratio<.8: return min(1.1,1+.1*(.8-ratio)/.8)
    if ratio>1.5: return max(.9,1-.1*(ratio-1.5)/1.5)
    return 1.0
def review(d,s,t,g,seconds,history,adaptive=True):
    ns=initial_stability(g) if s is None else update_stability(d,s,t,g)
    nd=initial_difficulty(g) if s is None else update_difficulty(d,g)
    base=next_interval(ns); k=latency_factor(seconds,history,g) if adaptive else 1
    return nd,ns,base,k,max(1/1440,base*k)
