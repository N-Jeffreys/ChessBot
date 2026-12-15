import time
import numpy as np
from scipy.interpolate import CubicSpline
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
Z_OFFSET = np.array([0.14,BOARD_SIDE/2]) #board zero offset from robot origin (x forward)
BOARD_CLEARANCE = 0.1 #lift height over board and pieces in metres
GRIPPER_LENGTH = 0.163 #from hinge
TUNE_HEIGHT = 0.003 #m tune the height that gripper grips (+up)
DYN_TUNE_Y = np.array([0,0,0.06,0.03,0])#m dynamic tune factor across robot reach. cubic spline
DYN_TUNE_X = np.array([0,0.14,0.3,0.37,0.5])#x coords of spline control points
MOVE_SPEED = 0.1 #speed of move in m/s
GRIP_TIME = 0.2 #s
HOME = [0,0.1, GRIPPER_LENGTH + TUNE_HEIGHT + BOARD_CLEARANCE]
TEMP_LOC = PosTarget(np.array([0,0.12, GRIPPER_LENGTH + TUNE_HEIGHT])) #capture drop locaion

#load URDF files
AL5DSolver = URDFRobot(r"C:\Users\natha\PycharmProjects\ChessBot\Robot Geometry\SimplifiedAL5DNoWrist.urdf") #used for IK solving
#print(AL5DSolver)

#DEFENITIONS ======================================

#class handles UCI to coordinate conversion and offset corrections. returns appropriate ove sequence for various standard moves
class Move:
    @staticmethod
    def __move_calc(square):
        #URDF treats x axis as angle 0 / forward
        #convert to square values (1-8)
        squarex, squarey  = int(square[1]),ord(square[0]) - 96
        #convert to x,y coordinates based on board side length. flip y coordinates
        coords = np.interp([squarex, squarey], [1,8], [0,BOARD_SIDE])*np.array([1,-1])
        #offset the x,y coordinates by the offset of the board origin#
        coords += Z_OFFSET
        # offset the required target by the length of the gripper (gripper end at coord)
        coords = PosTarget(np.append(coords, [GRIPPER_LENGTH+TUNE_HEIGHT]))
        # return trajectory points
        return coords

    @staticmethod
    def standard_move(sq1,sq2):
        start, end = Move.__move_calc(sq1), Move.__move_calc(sq2)
        return np.array([*start.move, *end.move,  HOME])

    @staticmethod
    def capture(sq1,sq2):
        start,end = Move.__move_calc(sq1), Move.__move_calc(sq2)
        return np.array([*end.move, *TEMP_LOC.move, *start.move, *end.move, HOME])

    @staticmethod
    def en_passant(sq1,sq2): #only works if robot playing white
        start, end = Move.__move_calc(sq1), Move.__move_calc(sq2)
        #calculate the position of the victim
        vict = PosTarget(end.pos + [-BOARD_SIDE/8,0,0]) #calculate the position of the victim piece
        return np.array([*vict.move, *TEMP_LOC.move, *start.move, *end.move, HOME])

    @staticmethod #currently only works if robot playing white
    def castle_qs():
        r_start, r_end = Move.__move_calc("a1"),Move.__move_calc("d1")
        k_start, k_end = Move.__move_calc("e1"),Move.__move_calc("c1")
        return np.array([*r_start.move,  *r_end.move, *k_start.move, *k_end.move, HOME])

    @staticmethod
    def castle_ks():
        r_start, r_end = Move.__move_calc("h1"),Move.__move_calc("f1")
        k_start, k_end = Move.__move_calc("e1"),Move.__move_calc("g1")
        return np.array([*r_start.move,  *r_end.move, *k_start.move, *k_end.move, HOME])

    @staticmethod
    def test(uci_string):
        squares = np.array([a + b for a, b in zip(uci_string[::2], uci_string[1::2])])
        moves = np.array([])
        print(squares)
        for square in squares:
            move = Move.__move_calc(square)
            print(move.move)
            np.append(moves, [*move.move])

        print(moves)
        return moves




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
    # compute ik solution for each element of the path ignoring angle requirements for the hand section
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
base_servo = Servo(2240, 460, True, symetric=True)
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
            sq1 = uci[0:2]
            sq2 = uci[2:4]
            match move_type:
                case "move":
                    move_points = Move.standard_move(sq1,sq2)
                case "capture":
                    move_points = Move.capture(sq1,sq2)
                case "castling_queenside":
                    move_points = Move.castle_qs
                case "castling_kingside":
                    move_points = Move.castle_ks
                case "en_passant":
                    move_points = Move.en_passant(sq1,sq2)
                case "test":
                    move_points = Move.test(uci)

            pivot_dists = np.linalg.norm(move_points[:,0:2], axis=1) #euclidian dist from pivot
            print("pivot distances", pivot_dists)
            tune_values = CubicSpline(DYN_TUNE_X, DYN_TUNE_Y)(pivot_dists)
            #print(tune_values)

            # angles to send to ssc board
            arm_angles = ikine(move_points)
            # print(arm_angles)
            arm_angles[:,2] += tune_values
            # print(arm_angles)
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

    print(main("a8d8","move", None))
