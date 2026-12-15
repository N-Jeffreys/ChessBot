import serial
# #from IK import ssc_send
import numpy as np
from spatialmath import SE3
from roboticstoolbox.models.URDF.URDFRobot import URDFRobot
AL5DSolver = URDFRobot(r"C:\Users\natha\PycharmProjects\ChessBot\Robot Geometry\SimplifiedAL5DNoWrist.urdf") #used for IK solving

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

    duration = 2000
    cmd = f"#0 P{angle_to_pulse(a1,2240,450,True, symetric=True)}" \
          f"#1 P{angle_to_pulse(a2,2230,650, invert_or=True)}" \
          f"#2 P{angle_to_pulse(a3,2330,670)}" \
          f"#3 P{angle_to_pulse(a4,1900,120, True)}" \
          f"#4 P{angle_to_pulse(agripper,2500,1000, True) }" \
          f"T{duration}\r".encode()  #

    ssc.write(cmd)
#
#
sol = AL5DSolver.ikine_LM(SE3.Trans(np.array([0.2,0,0.2])), mask=np.array([1, 1, 1, 0, 0, 0]))
a1,a2,a3 = sol.q
print(sol.q)
ssc_send(a1,a2,a3,np.pi/2,np.pi/2)
#[ 0.03749037 -1.07457468  1.27741181]

#ssc_send(0, -np.pi/2, np.pi/2, np.pi/2, 0)
#0.0  -2.40117122  2.16163719  1.81033036
# a = ["a","b","c"]
# b = ["d","e","f"]
# c = zip(a,b)
# d = enumerate(c)
# for i,j in d:
#     k,l = j
#     print(i,k,l)
#
# print(3%3)

# class PosTarget:
#   def __init__(self, pos):
#       tpos = pos + [0,0, 2]
#       self.move = np.array([tpos, pos, tpos])
#
#
# position = PosTarget(np.array([0.12,0,0.2]))
# print(position.move + [0,1,0])

#for visualiation only
# traj = rtb.mstraj(move_points, 0.1, 1, 2)  # tacc smooths path, qdmax max speed of joints
# ani = ikine(traj.q)
# AL5D.plot(ani, backend='pyplot')


# #plot 3d oints
# ax = plt.figure().add_subplot(projection='3d')
# ax.scatter(move_points[:, 0], move_points[:, 1], move_points[:, 2], marker="o")
# ax.set_aspect('equal')
# ax.set_xlabel('X')
# ax.set_ylabel('Y')
# ax.set_zlabel('Z')
# plt.show()


#try to connect to the SSC board for 60 seconds and exit if not connected
# time_start = time.time()
# while True:
#     try:
#        ssc = serial.Serial("COM4", baudrate=115200)
#
#        # #set start position
#        # angles, grippera = ikine(HOME)
#        # h1, h2, h3, h4 = angles
#        # ssc_send(h1,h2,h3,h4,grippera,200)
#
#        print("AL5D connected")
#        break
#     except:
#         time.sleep(1)
#         time_elapsed = time.time() - time_start
#         if time_elapsed >= 2:
#             if time_elapsed >= TIMEOUT:
#                 print("timed out - system closing")
#                 break
#                 #sys.exit()
#             continue
#         print("AL5D not connected")