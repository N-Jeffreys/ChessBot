import serial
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

    duration = 50
    cmd = f"#0 P{angle_to_pulse(a1,2250,450,True, symetric=True)}" \
          f"#1 P{angle_to_pulse(a2,2380,650, invert_or=True)}" \
          f"#2 P{angle_to_pulse(a3,2340,670)}" \
          f"#3 P{angle_to_pulse(a4,2000,170, True)}" \
          f"#4 P{angle_to_pulse(agripper,2500,500)}" \
          f"T{duration}\r".encode()
    ssc.write(cmd)


ssc_send(0,-2,1.6,1.6,0.5)
