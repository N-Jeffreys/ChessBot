import sys
import time
import chess
import time
import matplotlib.pyplot as plt
import numpy as np
import roboticstoolbox as rtb
from roboticstoolbox.models.URDF.URDFRobot import URDFRobot
from spatialmath import SE3
import serial

BOARD_SIDE = 0.2 #metres
Z_OFFSET = np.array([0.15,BOARD_SIDE/2]) #board zero offset from robot origin (x forward)
BOARD_CLEARANCE = 0.07 #clearance height over board and pieces in metres
GRIPPER_LENGTH = 0.118 #in m. must equal gripper length par in URDF
TUNE_HEIGHT = 0.03 #m tune the heigt that gripper grips
TIMEOUT = 1 #seconds -
MOVE_DURATION = 1000 #duration of move sent to SSC in ms
HOME = np.array([0.1,0, BOARD_CLEARANCE+GRIPPER_LENGTH])
TEMP_LOC = np.array([0.12,0, GRIPPER_LENGTH]) #temp location to place pieces during castling move

#load URDF files
AL5DSolver = URDFRobot(r"C:\Users\natha\PycharmProjects\ChessBotIK\Robot Geometry\SimplifiedAL5DNoWrist.urdf") #used for IK solving
AL5D = URDFRobot(r"C:\Users\natha\PycharmProjects\ChessBotIK\Robot Geometry\SimplifiedAL5D.urdf") #full arm including wrist - used for animation only
print(AL5DSolver)

#DEFENITIONS ======================================

#class handles UCI to coordinate conversion and offset corrections. returns appropriate ove sequence for various standard moves
class Move:
    @staticmethod
    def __move_calc(uci):
        #URDF treats x axis as angle 0 / forward
        #convert to square values (1-8)
        ssquarex, ssquarey  = int(uci[1]),ord(uci[0]) - 96
        esquarex, esquarey = int(uci[3]),ord(uci[2]) - 96
        #convert to x,y coordinates based on board side length. flip y coordinates
        start_coords = np.interp([ssquarex, ssquarey], [1,8], [0,BOARD_SIDE])*np.array([1,-1])
        end_coords = np.interp([esquarex, esquarey], [1,8], [0,BOARD_SIDE])*np.array([1,-1])
        #offset the x,y coordinates by the offset of the board origin#
        start_coords += Z_OFFSET
        end_coords += Z_OFFSET
        # offset the required target by the length of the gripper (gripper edn at coord)
        start_coords = np.append(start_coords, [GRIPPER_LENGTH+TUNE_HEIGHT])
        end_coords = np.append(end_coords, [GRIPPER_LENGTH+TUNE_HEIGHT])
        # set intermediate points above the board pieces
        t1 = start_coords + [0,0, BOARD_CLEARANCE]
        t2 = end_coords + [0,0, BOARD_CLEARANCE]
        # return trajectory points
        return [start_coords, t1, t2, end_coords]

    @staticmethod
    def standard_move(uci):
        start_coords, t1, t2, end_coords = Move.__move_calc(uci)
        return np.array([HOME, t1, start_coords, t1, t2, end_coords, t2, HOME]), [0,0,1,0,0,2,0,0]

    @staticmethod
    def attack(uci):
        start_coords, t1, t2, end_coords = Move.__move_calc(uci)
        return np.array([HOME, t2, end_coords, t2, HOME, t1, start_coords, t1, t2, end_coords, t2, HOME])

    @staticmethod
    def en_passant(uci): #CHECK WORKS WITH CHANGED AXIS
        start_coords, t1, t2, end_coords = Move.__move_calc(uci)
        victim = start_coords + [0,BOARD_SIDE/8,0] #calculate the position of the victim piece
        tv = victim + [0,0,BOARD_CLEARANCE]
        return np.array([HOME, tv, victim, tv, HOME, t1, start_coords, t1, t2, end_coords, t2, HOME])

    @staticmethod #complete MOVE INCOMPLETE
    def castle(uci):
        start_coords, t1, t2, end_coords = Move.__move_calc(uci)
        ttemp_loc = TEMP_LOC + [0,0,BOARD_CLEARANCE]
        return np.array([HOME, t2, end_coords, t2, ttemp_loc, TEMP_LOC, ttemp_loc, t1, start_coords, t1, t2, end_coords, t2, HOME])

#convert angle in rad to pulse ms
def angle_to_pulse(angle,pwmax,pwmin,invert_pos=False,invert_or=False,symetric=False):
    amax = np.pi/2 if symetric else np.pi
    amin = -np.pi/2 if symetric else 0
    if invert_or: angle = -angle
    if invert_pos:
        return int(np.interp(angle, [amin, amax], [pwmax, pwmin]))
    else:
        return int(np.interp(angle, [amin, amax], [pwmin, pwmax]))


def ikine(points):
    # convert to SE3 format for solver
    points_se3 = [SE3.Trans(p) for p in points]
    # compute ik solution for each element of the path ignoring angle requirements | CHANGE TO IK JUST 4 REQUIRED POINTS
    sol = AL5DSolver.ikine_LM(points_se3, mask=np.array([1, 1, 1, 0, 0, 0]))  # mask ignore rotation constraint
    # compute and add the required angle keep wrist pointing down
    sol = np.column_stack((sol.q, [-sum(state[1:]) + np.pi / 2 for state in sol.q]))

    return sol

#MAIN===========================================================

#try to connect to the SSC board for 60 seconds and exit if not connected
time_start = time.time()
while True:
    try:
       ssc = serial.Serial("COM4", baudrate=115200)

       # #set start position
       # angles, grippera = ikine(HOME)
       # h1, h2, h3, h4 = angles
       # ssc_send(h1,h2,h3,h4,grippera,200)

       print("AL5D connected")
       break
    except:
        time.sleep(1)
        time_elapsed = time.time() - time_start
        if time_elapsed >= 2:
            if time_elapsed >= TIMEOUT:
                print("timed out - system closing")
                break
                #sys.exit()
            continue
        print("AL5D not connected")

move_points, gripper_states = Move.standard_move("h1a1")
#angles to send to ssc board
arm_states = ikine(move_points)#traj.q)

for angles, gripper_state in zip(arm_states, gripper_states):
    # tune command string pwm values. gripper rotation servo skipped
    cmd = f"#0 P{angle_to_pulse(angles[0], 2250, 450, True, symetric=True)}" \
          f"#1 P{angle_to_pulse(angles[1], 2300, 650, invert_or=True)}" \
          f"#2 P{angle_to_pulse(angles[2], 2340, 670)}" \
          f"#3 P{angle_to_pulse(angles[3], 1900, 120, True)}" \
          f"T{MOVE_DURATION}\r".encode()
    ssc.write(cmd)

    if gripper_state:
        gangle = 0 if gripper_state == 0 else np.pi/2
        cmd = f"#5 P{angle_to_pulse(gangle, 2500, 500, True)}" \
              f"T{MOVE_DURATION}\r".encode()
        ssc.write(cmd)

    # sleep between SSc writes to allow move to finish
    time.sleep(MOVE_DURATION / 1000 + 0.05)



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