"""Local optical check for simple straight directed graphs with filled circular nodes."""
from itertools import combinations
import base64
import io

from PIL import Image, ImageFilter


def open_gray(image):
    return Image.open(io.BytesIO(base64.b64decode(image["base64"]))).convert("L")


def focus(image):
    """Trim empty scan margins for the second, independent reading."""
    import numpy as np
    gray = open_gray(image)
    mask = np.asarray(gray) < 155
    ys, xs = np.where(mask)
    if not len(xs):
        return image
    box = (max(0,int(xs.min())-12),max(0,int(ys.min())-12),
           min(gray.width,int(xs.max())+13),min(gray.height,int(ys.max())+13))
    gray = gray.crop(box)
    scale = min(2.0, 1920/max(gray.size))
    if scale>1.05:
        gray = gray.resize(tuple(round(s*scale) for s in gray.size),Image.Resampling.LANCZOS)
    out = io.BytesIO()
    gray.filter(ImageFilter.UnsharpMask(1.25,135,3)).save(out,"JPEG",quality=94)
    return dict(mimeType="image/jpeg",base64=base64.b64encode(out.getvalue()).decode())


def dots(gray):
    import numpy as np
    ink = np.asarray(gray) < 140
    total = np.pad(ink.astype("int32"),((1,0),(1,0))).cumsum(0,dtype="int32").cumsum(1,dtype="int32")
    for size in (9,7,5):
        sums = total[size:,size:] - total[:-size,size:] - total[size:,:-size] + total[:-size,:-size]
        y,x = np.where(sums >= size*size*.94)
        if len(y)>60000:
            return
        if not len(y):
            continue
        pixels = set(zip(x.tolist(),y.tolist()))
        centers=[]
        while pixels:
            stack=[pixels.pop()]
            group=[]
            while stack:
                a,b=stack.pop()
                group.append((a,b))
                for neighbor in ((a-1,b),(a+1,b),(a,b-1),(a,b+1)):
                    if neighbor in pixels:
                        pixels.remove(neighbor)
                        stack.append(neighbor)
            if len(group) > 400:
                continue
            points=np.array(group)
            span=np.ptp(points,axis=0)
            if max(span)>23 or max(span)>2*min(span)+4:
                continue
            centers.append(points.mean(axis=0)+size//2)
        if 2<=len(centers)<=90:
            yield centers


def arrow(ink,a,b):
    """Look for two converging wings, using distance along and across the shaft."""
    import numpy as np
    length=np.linalg.norm(b-a)
    if length<40:
        return None
    unit=(b-a)/length
    normal=np.array([-unit[1],unit[0]])
    extent=min(32,int(length*.20))
    along=np.arange(int(length*.12),int(length*.88))
    normal_steps=np.arange(-extent,extent+1)
    xy=np.rint(a+along[:,None,None]*unit+normal_steps[None,:,None]*normal).astype(int)
    scan=ink[xy[:,:,1].clip(0,ink.shape[0]-1),xy[:,:,0].clip(0,ink.shape[1]-1)]
    # The vertex dots may be slightly offset from the shafts in scanned books.
    # Robustly fit the baseline before looking for wings on either side.
    center=extent
    window=min(11,extent)
    mid=scan[:,center-window:center+window+1]
    present=mid.any(axis=1)
    if present.mean()<.84:
        return None
    y=np.argmax(mid,axis=1)-window
    x=along
    good=present
    for tol in (4,2.7,2.1):
        m,c=np.polyfit(x[good],y[good],1)
        good=present & (abs(y-m*x-c)<tol)
        if good.sum() < len(x)*.55:
            return None
    if abs(m)>.16 or max(abs(c),abs(m*length+c))>12:
        return None
    positions=normal_steps[None,:]-m*along[:,None]-c
    signs=[]
    for side in (-1,1):
        i,j=np.where(scan & (positions*side>=4) & (along[:,None]>length*.18) & (along[:,None]<length*.82))
        if len(i)<5:
            return 0
        distance=np.round(abs(positions[i,j])).astype(int)
        heights=np.unique(distance)
        # Distant labels and crossing lines are disconnected from the arrowhead.
        gaps=np.flatnonzero(np.diff(heights)>2)
        if len(gaps):
            heights=heights[:gaps[0]+1]
        if len(heights)<5 or heights[0]>8:
            return 0
        offset=np.array([np.median(along[i[distance==h]]) for h in heights])
        jumps=np.flatnonzero(abs(np.diff(offset))>6)
        if len(jumps):
            offset=offset[:jumps[0]+1]
            heights=heights[:len(offset)]
        if len(offset)<5:
            return 0
        depth=heights
        slope, tip=np.polyfit(depth,offset,1)
        if (abs(slope)<.22 or abs(slope)>4 or np.median(abs(offset-depth*slope-tip))>3.5
                or not .20*length<tip<.80*length):
            return 0
        signs.append((1 if slope<0 else -1,tip))
    if signs[0][0]!=signs[1][0] or abs(signs[0][1]-signs[1][1])>14:
        return 0
    return signs[0][0]


def optical_edges(image, rows):
    import numpy as np
    gray=open_gray(image)
    ink=np.asarray(gray)<211
    n=sum(map(len,rows))
    for centers in dots(gray):
        if len(centers)<n:
            continue
        arcs=[]
        uncertain=[]
        for i,j in combinations(range(len(centers)),2):
            a,b=centers[i],centers[j]
            if np.linalg.norm(b-a)<40:
                continue
            # Segments passing through another vertex are not single edges.
            t=(np.array(centers)-a)@(b-a)/((b-a)@(b-a))
            if np.any((t>.10)&(t<.90)&(np.linalg.norm(centers-a-t[:,None]*(b-a),axis=1)<9)):
                continue
            direction=arrow(ink,a,b)
            if direction==0:
                reverse=arrow(ink,b,a)
                if reverse:
                    direction=-reverse
            if direction:
                arcs.append((i,j) if direction>0 else (j,i))
            elif direction==0:
                uncertain.append((i,j))
        vertices=set(v for pair in arcs for v in pair)
        if len(vertices)!=n or any(i in vertices and j in vertices for i,j in uncertain):
            continue
        by_y=sorted(vertices,key=lambda v:centers[v][1])
        mapping={}
        for row in rows:
            group=by_y[:len(row)]
            by_y=by_y[len(row):]
            if centers[group[-1]][1]-centers[group[0]][1]>max(12,gray.height*.025):
                break
            mapping.update(zip(sorted(group,key=lambda v:centers[v][0]),row))
        if len(mapping)==n:
            return sorted([mapping[i],mapping[j]] for i,j in arcs)
    return None
