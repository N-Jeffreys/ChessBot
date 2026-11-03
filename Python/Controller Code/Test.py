import serial
#from IK import ssc_send
import numpy as np
ssc = serial.Serial("COM4", baudrate=115200)

def ssc_send(a1,a2,a3,a4,agripper):
    global ssc
    def angle_to_pulse(angle,pwmax,pwmin,invert_pos=False,invert_or=False,symetric=False):
        amax = np.pi/2 if symetric else np.pi
        amin = -np.pi/2 if symetric else 0
        if invert_or: angle = -angle
        if invert_pos:
            return int(np.interp(angle, [amin, amax], [pwmax, pwmin]))
        else:
            return int(np.interp(angle, [amin, amax], [pwmin, pwmax]))

    duration = 1000
    cmd = f"#0 P{angle_to_pulse(a1,2250,450,True, symetric=True)}" \
          f"#1 P{angle_to_pulse(a2,2300,650, invert_or=True)}" \
          f"#2 P{angle_to_pulse(a3,2340,670)}" \
          f"#3 P{angle_to_pulse(a4,1900,120, True)}" \
          f"#5 P{angle_to_pulse(agripper,2500,500, True) }" \
          f"T{duration}\r".encode()
    ssc.write(cmd)


ssc_send(0,-np.pi/2,np.pi/2,np.pi/2,0)
#0.0  -2.40117122  2.16163719  1.81033036


class PosTarget:
  def __init__(self, pos):
      tpos = pos + [0,0, 2]
      self.move = np.array([tpos, pos, tpos])


position = PosTarget(np.array([0.12,0,0.2]))
print([*position.move,1,2,3])