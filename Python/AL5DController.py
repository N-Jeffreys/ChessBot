import time
import numpy as np
from matplotlib import pyplot as plt
from roboticstoolbox.models.URDF.URDFRobot import URDFRobot
from spatialmath import SE3
import serial

# used to store arm grab and clearance positions in single object
class PosTarget:
    def __init__(self, pos):
        self.pos = pos
        tpos = pos + [0,0, BOARD_CLEARANCE]
        self.move = np.array([tpos,pos,tpos])

#!! X=FORWARD | POS FORMAT = [x,y,z]!!
BOARD_SIDE = 0.215 #0.294 #metres
Z_OFFSET = np.array([0.138,BOARD_SIDE/2+0.005]) #board zero offset from robot origin (x forward)
BOARD_CLEARANCE = 0.1 #lift height over board and pieces in metres
GRIPPER_LENGTH = 0.16 #from hinge
TUNE_HEIGHT = 0.01 #m tune the height that gripper grips (+up)
DYN_TUNE_HEIGHT = -0.015 #m dynamic tune height proportional to dist of gripper from base origin (defines maximum adjustment)
MOVE_SPEED = 0.1 #speed of move in m/s
GRIP_TIME = 0.2 #s
HOME = [0,0.1, GRIPPER_LENGTH + TUNE_HEIGHT + BOARD_CLEARANCE]
TEMP_LOC = PosTarget(np.array([0.15,-0.2, GRIPPER_LENGTH + TUNE_HEIGHT])) #temp location to place pieces during castling move

#load URDF files
AL5DSolver = URDFRobot(r"C:\Users\natha\PycharmProjects\ChessBot\Robot Geometry\SimplifiedAL5DNoWrist.urdf") #used for IK solving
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
        #calculate the dynamic tuning height to account for gripper height inconsistency
        dyn_tune_start = np.interp([ssquarex], [1, 8], [0, 1]) * DYN_TUNE_HEIGHT
        dyn_tune_end = np.interp([esquarex], [1, 8], [0, 1]) * DYN_TUNE_HEIGHT
        # offset the required target by the length of the gripper (gripper end at coord)
        start_coords = PosTarget(np.append(start_coords, [GRIPPER_LENGTH+TUNE_HEIGHT+dyn_tune_start]))
        end_coords = PosTarget(np.append(end_coords, [GRIPPER_LENGTH+TUNE_HEIGHT+dyn_tune_end]))
        # return trajectory points
        return [start_coords, end_coords]

    @staticmethod
    def standard_move(uci):
        start, end = Move.__move_calc(uci)
        return np.array([*start.move, *end.move,  HOME])

    @staticmethod
    def capture(uci):
        start,end = Move.__move_calc(uci)
        return np.array([*end.move, *TEMP_LOC.move, *start.move, *end.move, HOME])

    @staticmethod
    def en_passant(uci): #CHECK WORKS WITH CHANGED AXIS
        start, end = Move.__move_calc(uci)
        #calculate the position of the victim
        vict = PosTarget(start.move + [0,BOARD_SIDE/8,0]) #calculate the position of the victim piece
        return np.array([*vict.move, *TEMP_LOC.move, *start.move, *end.move, HOME])

    @staticmethod #complete MOVE INCOMPLETE
    def castle(uci):
        start, end = Move.__move_calc(uci)
        return np.array([end.move, TEMP_LOC.move, start.move, end.move, HOME])

#servo class stroes tunings for each servo
class Servo:

    def __init__(self, pwmax,pwmin,invert_pos=False,invert_or=False,symetric=False):
        self.pwmax = pwmax
        self.pwmin = pwmin
        self.invert_pos = invert_pos
        self.invert_or = invert_or
        self.symetric = symetric

    # convert angle in rad to pulse ms
    def pulse(self, angle):
        amax = np.pi/2 if self.symetric else np.pi
        amin = -np.pi/2 if self.symetric else 0
        if self.invert_or: angle = -angle
        if self.invert_pos:
            pulse = int(np.interp(angle, [amin, amax], [self.pwmax, self.pwmin]))
        else:
            pulse =  int(np.interp(angle, [amin, amax], [self.pwmin, self.pwmax]))
        return pulse

def ikine(points):
    # convert to SE3 format for solver
    points_se3 = [SE3.Trans(p) for p in points]
    # compute ik solution for each element of the path ignoring angle requirements
    sol = AL5DSolver.ikine_LM(points_se3, mask=np.array([1, 1, 1, 0, 0, 0]))  # mask ignores rotation constraint
    # compute and add the required angle keep wrist pointing down skippinf the base rotation angle
    sol = np.column_stack((sol.q, [-sum(state[1:]) + np.pi / 2 for state in sol.q]))
    return sol

def move_motors(angles_list, duration):
    global ssc
    cmd=""
    for index, angle in enumerate(angles_list):
        if not angle is None:
            pulse = servo_list[index].pulse(angle)
            cmd += f"#{index}P{pulse}"
            
    cmd += f"T{duration*1000}\r"
    ssc.write(cmd.encode())
    # sleep between SSc writes to allow move to finish
    time.sleep(duration+0.05)

#instantiate servos
base_servo = Servo(2240, 500, True, symetric=True)
shoulder_servo = Servo(2230, 650, invert_or=True)
elbow_servo = Servo(2330, 670)
wrist_servo = Servo(1900, 120, True)
gripper_servo = Servo(2500, 600, True)
servo_list = [base_servo, shoulder_servo, elbow_servo, wrist_servo, gripper_servo]


#MAIN===========================================================
#add move type
def main(uci, move_type, progress_callback):
    global ssc
    g_angle = np.pi / 2 #start gripper open

    try:
        # check if ssc connection not set up
        if 'ssc' not in globals() or not ssc.is_open:
            # if so try and connect
            ssc = serial.Serial("COM4", baudrate=115200)

        # calculate required move points
        if uci =="home":
            #ikine must recieve multiple points
            move_points = np.array([HOME,HOME])
            arm_angles = ikine(move_points)
            move_motors([*arm_angles[0], g_angle], 1)
        else:
            match move_type:
                case "move":
                    move_points = Move.standard_move(uci)
                case "capture":
                    move_points = Move.capture(uci)



            # angles to send to ssc board
            arm_angles = ikine(move_points)
            last_pos = HOME

            progress_callback.emit("arm moving...")

            for index, angles_pos in enumerate(zip(arm_angles, move_points)): #pos iterates through z heights to allow gripper change state detection
                angles, pos = angles_pos
                distance = np.linalg.norm(pos-last_pos)
                last_pos = pos
                duration = distance/MOVE_SPEED
                move_motors([*angles, None], duration)

                #if the gripper is at a pickup/putdoen position alternate the gripper
                if (index+2) % 3 == 0:
                    g_angle = 0 if g_angle else np.pi/2
                    move_motors([None,None,None,None,g_angle], GRIP_TIME)

        return "IDLE"

    except serial.SerialException:
        #return message to output on GUI
        return "AL5D not connected"

#runs only if module run directly (for debugging)
if __name__ == "__main__":
    print(main("h7h5","move", None))
