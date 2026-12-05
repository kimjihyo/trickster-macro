"""Conservative world-click area, excluding the standard game HUD."""
def safe_point(x,y,width,height):
    return 245<=x<=width-340 and 155<=y<=height-250

def clear_of_players(point,players):
    # Avoid both occupied ground and the visible body above another avatar's feet.
    return all(not (abs(point[0]-x)<38 and y-88<point[1]<y+28) for x,y in players)

def clear_of_monsters(point,monsters):
    for mob in monsters:
        if mob['hp']<=0 or not mob.get('targetable',True):continue
        x,y=mob['position']
        left,top,right,bottom=mob.get('bounds',(-24,-64,24,8))
        if x+left-4<=point[0]<=x+right+4 and y+top-4<=point[1]<=y+bottom+4:return False
    return True

