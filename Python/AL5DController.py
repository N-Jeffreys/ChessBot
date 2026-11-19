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

BOARD_SIDE = 0.211 #metres
Z_OFFSET = np.array([0.14,BOARD_SIDE/2-0.01]) #board zero offset from robot origin (x forward)
BOARD_CLEARANCE = 0.1 #clearance height over board and pieces in metres
GRIPPER_LENGTH = 0.118 #in m. must equal gripper length par in URDF
TUNE_HEIGHT = 0.04 #m tune the height that gripper grips (+up)
TIMEOUT = 1 #seconds -
MOVE_SPEED = 500 #speed of move sent to SSC in uS per second
GRIP_SPEED = 1000
HOME = np.array([0.1,0, GRIPPER_LENGTH + TUNE_HEIGHT + BOARD_CLEARANCE])
TEMP_LOC = PosTarget(np.array([0.12,0, GRIPPER_LENGTH + TUNE_HEIGHT])) #temp location to place pieces during castling move

#load URDF files
AL5DSolver = URDFRobot(r"C:\Users\natha\PycharmProjects\ChessBot\Robot Geometry\SimplifiedAL5DNoWrist.urdf") #used for IK solving
#AL5D = URDFRobot(r"C:\Users\natha\PycharmProjects\ChessBot\Robot Geometry\SimplifiedAL5D.urdf") #full arm including wrist - used for animation only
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

#servo class stroes tunings for each servo
class Servo:

    def __init__(self, pwmax,pwmin,invert_pos=False,invert_or=False,symetric=False):
        self.pwmax = pwmax
        self.pwmin = pwmin
        self.invert_pos = invert_pos
        self.invert_or = invert_or
        self.symetric = symetric
        self.last_pulse = -1

    # convert angle in rad to pulse ms
    def pulse(self, angle):
        amax = np.pi/2 if self.symetric else np.pi
        amin = -np.pi/2 if self.symetric else 0
        if self.invert_or: angle = -angle
        if self.invert_pos:
            pulse = int(np.interp(angle, [amin, amax], [self.pwmax, self.pwmin]))
        else:
            pulse =  int(np.interp(angle, [amin, amax], [self.pwmin, self.pwmax]))

        #determine the distance being moved based on the last pulse to allow dynamic wait time. if first signal asssume longest move
        distance = abs(pulse - self.last_pulse) if self.last_pulse > 0 else 2500
        self.last_pulse = pulse
        return pulse, distance

def ikine(points):
    # convert to SE3 format for solver
    points_se3 = [SE3.Trans(p) for p in points]
    # compute ik solution for each element of the path ignoring angle requirements
    sol = AL5DSolver.ikine_LM(points_se3, mask=np.array([1, 1, 1, 0, 0, 0]))  # mask ignores rotation constraint
    # compute and add the required angle keep wrist pointing down
    sol = np.column_stack((sol.q, [-sum(state[1:]) + np.pi / 2 for state in sol.q]))

    return sol

def move_motors(angles_list, speed):
    global ssc
    cmd=""
    for index, angle in enumerate(angles_list):
        if not angle is None:
            pulse, distance = servo_list[index].pulse(angle)
            cmd += f"#{index}P{pulse}"

    cmd += f"S{speed}\r"
    print(cmd)
    ssc.write(cmd.encode())
    # sleep between SSc writes to allow move to finish
    time.sleep(speed/distance + 0.05)

#instantiate servos
base_servo = Servo(2250, 450, True, symetric=True)
shoulder_servo = Servo(2230, 650, invert_or=True)
elbow_servo = Servo(2330, 670)
wrist_servo = Servo(1900, 120, True)
gripper_servo = Servo(2500, 1000, True)
servo_list = [base_servo, shoulder_servo, elbow_servo, wrist_servo, gripper_servo]


#MAIN===========================================================
def main(uci):#, progress_callback):
    global ssc

    # calculate required move points
    if uci =="home":
        move_points = HOME
    else:
        move_points = Move.standard_move(uci)

    # angles to send to ssc board
    arm_states = ikine(move_points)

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
        move_motors([None,None,None,None,g_angle], GRIP_SPEED)
    except serial.SerialException as e:
        #return message to output on GUI
        return "AL5D has been disconnected"

    #progress_callback.emit("Arm moving...")
    for angles, pos in zip(arm_states, move_points[:,2]): #pos iterates through z heights to allow gripper change state detection
        move_motors([*angles, None], MOVE_SPEED)

        #if the gripper is at board height (grip position) alternate the state of the gripper
        if pos <= GRIPPER_LENGTH + TUNE_HEIGHT:
            g_angle = 0 if g_angle else np.pi/2
            move_motors([None,None,None,None,g_angle], GRIP_SPEED)

    return "IDLE"

#runs only if module run directly (for debugging)
if __name__ == "__main__":
    print(main("e1h1"))