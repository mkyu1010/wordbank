import math
W=[.2120,1.2931,2.3065,8.2956,6.4133,.8334,3.0194,.0010,1.8722,.1666,.7960,1.4835,.0614,.2629,1.6483,.6014,1.8729,.5425,.0912,.0658,.1542]
F=.9**(-1/W[20])-1
def grade(g):
    if type(g) is not int or g not in range(1,5): raise ValueError('Invalid grade')
def clamp(d): return max(1,min(10,d))
def retrievability(t,s):
    if not math.isfinite(t) or not math.isfinite(s) or t<0 or s<=0: raise ValueError('Invalid memory state')
    return (1+F*t/s)**(-W[20])
def initial_stability(g):
    grade(g); return W[g-1]
def initial_difficulty(g):
    grade(g); return clamp(W[4]-math.exp(W[5]*(g-1))+1)
def update_stability(d,s,t,g):
    grade(g); r=retrievability(t,s)
    if not 1<=d<=10: raise ValueError('Invalid difficulty')
    if t<1:
        k=math.exp(W[17]*(g-3+W[18]))*s**(-W[19]); n=s*(max(1,k) if g>=2 else k)
    elif g==1:
        n=min(W[11]*d**(-W[12])*((s+1)**W[13]-1)*math.exp(W[14]*(1-r)),s/math.exp(W[17]*W[18]))
    else:
        n=s*(1+math.exp(W[8])*(11-d)*s**(-W[9])*math.expm1(W[10]*(1-r))*(W[15] if g==2 else 1)*(W[16] if g==4 else 1))
    return max(.001,n)
def update_difficulty(d,g):
    grade(g)
    if not 1<=d<=10: raise ValueError('Invalid difficulty')
    return clamp(W[7]*(W[4]-math.exp(3*W[5])+1)+(1-W[7])*(d-W[6]*(g-3)*(10-d)/9))
def next_interval(s,p=.9):
    if not math.isfinite(s) or s<=0 or not 0<p<1: raise ValueError('Invalid interval')
    return s/F*(p**(-1/W[20])-1)
