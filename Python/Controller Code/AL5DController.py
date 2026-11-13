import time
import numpy as np
from matplotlib import pyplot as plt
from roboticstoolbox.models.URDF.URDFRobot import URDFRobot
from spatialmath import SE3
import serial

# used to store arm grab and clearance positions in single object
class PosTarget:
  def __init__(self, pos):
    tpos = pos + [0,0, BOARD_CLEARANCE]
    self.move = np.array([tpos,pos,tpos])

BOARD_SIDE = 0.2 #metres
Z_OFFSET = np.array([0.25,BOARD_SIDE/2]) #board zero offset from robot origin (x forward)
BOARD_CLEARANCE = 0.07 #clearance height over board and pieces in metres
GRIPPER_LENGTH = 0.118 #in m. must equal gripper length par in URDF
TUNE_HEIGHT = 0.02 #m tune the height that gripper grips (+up)
TIMEOUT = 1 #seconds -
MOVE_DURATION = 1000 #duration of move sent to SSC in ms
HOME = np.array([0.24,0, GRIPPER_LENGTH + TUNE_HEIGHT + BOARD_CLEARANCE])
TEMP_LOC = PosTarget(np.array([0.12,0, GRIPPER_LENGTH + TUNE_HEIGHT])) #temp location to place pieces during castling move

#load URDF files
AL5DSolver = URDFRobot(r"C:\Users\natha\PycharmProjects\ChessBot\Robot Geometry\SimplifiedAL5DNoWrist.urdf") #used for IK solving
AL5D = URDFRobot(r"C:\Users\natha\PycharmProjects\ChessBot\Robot Geometry\SimplifiedAL5D.urdf") #full arm including wrist - used for animation only
#print(AL5DSolver)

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
        # offset the required target by the length of the gripper (gripper end at coord)
        start_coords = PosTarget(np.append(start_coords, [GRIPPER_LENGTH+TUNE_HEIGHT])) 
        end_coords = PosTarget(np.append(end_coords, [GRIPPER_LENGTH+TUNE_HEIGHT]))
        # return trajectory points
        return [start_coords, end_coords]

    @staticmethod
    def standard_move(uci):
        start, end = Move.__move_calc(uci)
        return np.array([HOME, *start.move, *end.move,  HOME])

    @staticmethod
    def attack(uci):
        start,end = Move.__move_calc(uci)
        return np.array([HOME, *end.move, *TEMP_LOC.move, *start.move, *end.move, HOME])

    @staticmethod
    def en_passant(uci): #CHECK WORKS WITH CHANGED AXIS
        start, end = Move.__move_calc(uci)
        #calculate the position of the victim
        vict = PosTarget(start.move + [0,BOARD_SIDE/8,0]) #calculate the position of the victim piece
        return np.array([HOME, *vict.move, *TEMP_LOC.move, *start.move, *end.move, HOME])

    @staticmethod #complete MOVE INCOMPLETE
    def castle(uci):
        start, end = Move.__move_calc(uci)
        return np.array([HOME, end.move, TEMP_LOC.move, start.move, end.move, HOME])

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
    # compute ik solution for each element of the path ignoring angle requirements
    sol = AL5DSolver.ikine_LM(points_se3, mask=np.array([1, 1, 1, 0, 0, 0]))  # mask ignores rotation constraint
    # compute and add the required angle keep wrist pointing down
    sol = np.column_stack((sol.q, [-sum(state[1:]) + np.pi / 2 for state in sol.q]))

    return sol

def move_gripper(state):
    global ssc
    cmd = f"#5 P{angle_to_pulse(state, 2200, 500, True)}" \
          f"T{MOVE_DURATION}\r".encode()
    ssc.write(cmd)

#MAIN===========================================================
def execute(uci, progress_callback):
    global ssc

    # calculate required move points
    move_points = Move.standard_move(uci)
    # send data back to GUI
    #progress_callback.emit("Computing motor angles...")
    # angles to send to ssc board
    arm_states = ikine(move_points)

    #plot 3d oints
    # ax = plt.figure().add_subplot(projection='3d')
    # ax.scatter(move_points[:, 0], move_points[:, 1], move_points[:, 2], marker="o")
    # ax.set_aspect('equal')
    # ax.set_xlabel('X')
    # ax.set_ylabel('Y')
    # ax.set_zlabel('Z')
    # plt.show()

    #check if ssc connection not set up
    if 'ssc' not in globals() or not ssc.is_open:
        #if so try and connect
        try:
            ssc = serial.Serial("COM4", baudrate=115200)
        #but if not connected
        except serial.SerialException as e:
            return "AL5D not connected"

    #ensure gripper starts open
    g_angle = np.pi/2
    #attempt to move gripper - if fails the ssc has been disconnected
    try:
        move_gripper(g_angle)
    except serial.SerialException as e:
        #return message to output on GUI
        return "AL5D has been disconnected"

    progress_callback.emit("Arm moving...")
    for angles, pos in zip(arm_states, move_points[:,2]): #pos iterates through z heights to allow gripper change state detection
        # tune command string pwm values. gripper rotation servo skipped
        cmd = f"#0 P{angle_to_pulse(angles[0], 2250, 450, True, symetric=True)}" \
              f"#1 P{angle_to_pulse(angles[1], 2300, 650, invert_or=True)}" \
              f"#2 P{angle_to_pulse(angles[2], 2300, 670)}" \
              f"#3 P{angle_to_pulse(angles[3], 1900, 120, True)}" \
              f"T{MOVE_DURATION}\r".encode()

        ssc.write(cmd)

        # sleep between SSc writes to allow move to finish
        time.sleep(MOVE_DURATION / 1000 + 0.05)

        #if the gripper is at board height (grip position) alternate the state of the gripper
        if pos <= GRIPPER_LENGTH + TUNE_HEIGHT:
            g_angle = 0 if g_angle else np.pi/2
            move_gripper(g_angle)
            time.sleep(MOVE_DURATION / 1000 + 0.05)

    return "IDLE"


#print(execute("d1f1"))