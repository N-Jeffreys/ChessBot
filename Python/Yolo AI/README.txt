Step 1: must be running on python version 3.11 (I am running it on 3.11.9). This only has to be installed to the Venv (my main python version is still 3.15.0)
step 2: Launch the virtual environment (you can check it is running the correct python version in the venv using "py --version")
Step 3: all requirements in the requirements.txt must be installed this can be performed using the commands:	python -m pip install --upgrade pip
														python -m pip install -r requirements.txt
Step 4: run the ChessBotFinal.py file using: python ChessBotFinal.py
Step 5: it should be self explanatory enough to follow the terminal instructions. you need to look at both the terminal and control window to operate the program. upon launch when it asks for the stockfish execuable you need to give it the path of wherever this file ends up in your pc: .\Chess Bot Final\stockfish\stockfish-windows-x86-64-universal.exe

NOTES:
ALWASY START A GAME FROM THE STARTING CHESS POSITION. the program will ask you to correct the detections for the start of the game which acts as memory for it going forward. if you try to start the detections on a partially played board it will get things wrong and the robot will break. You can use the middle restart button to start the robot again but make sure the board is reset before you press capture again. 