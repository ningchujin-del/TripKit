"""Explicit WGS84 -> GCJ02 ingestion conversion; never convert GCJ02 twice."""
import math


def wgs84_to_gcj02(lng, lat):
    if not (73 < lng < 136 and 3 < lat < 54):
        return lng, lat
    x, y = lng-105, lat-35
    dlat = -100+2*x+3*y+.2*y*y+.1*x*y+.2*math.sqrt(abs(x))
    dlng = 300+x+2*y+.1*x*x+.1*x*y+.1*math.sqrt(abs(x))
    common = (20*math.sin(6*x*math.pi)+20*math.sin(2*x*math.pi))*2/3
    dlat += common+(20*math.sin(y*math.pi)+40*math.sin(y/3*math.pi))*2/3+(160*math.sin(y/12*math.pi)+320*math.sin(y*math.pi/30))*2/3
    dlng += common+(20*math.sin(x*math.pi)+40*math.sin(x/3*math.pi))*2/3+(150*math.sin(x/12*math.pi)+300*math.sin(x/30*math.pi))*2/3
    rad = lat/180*math.pi
    magic = 1-.00669342162296594323*math.sin(rad)**2
    dlat = dlat*180/((6378245*(1-.00669342162296594323))/(magic*math.sqrt(magic))*math.pi)
    dlng = dlng*180/(6378245/math.sqrt(magic)*math.cos(rad)*math.pi)
    return lng+dlng, lat+dlat
