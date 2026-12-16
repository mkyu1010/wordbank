def similarity(a,b):
    a,b=a.casefold(),b.casefold(); row=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        new=[i]
        for j,y in enumerate(b,1): new.append(min(new[-1]+1,row[j]+1,row[j-1]+(x!=y)))
        row=new
    return 1-row[-1]/max(1,len(a),len(b))
