"""Standalone TWO stationary webcams -> chessboard FEN, chess-aware voting.

Requires: opencv-python, numpy, scipy, ultralytics, python-chess.
Requires your trained chess-model-yolov8m.pt alongside this script.

Run: python DualWebcamV12_cleaned.py
Use the browser dashboard for capture, calibration, reset and quit.
Saved calibration is reused if webcam resolution is unchanged.
FEN uses placeholder side-to-move and other game metadata.
"""
import argparse
import csv
import json
import threading
import queue
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from collections import defaultdict
import cv2
import numpy as np
from scipy.optimize import linear_sum_assignment
from ultralytics import YOLO
import chess
import chess.svg
import chess.engine

SIZE = 800
PIECES = {"pawn": chess.PAWN, "knight": chess.KNIGHT,
          "bishop": chess.BISHOP, "rook": chess.ROOK,
          "queen": chess.QUEEN, "king": chess.KING}


def parse_piece(label):
    words = label.lower().replace("_", " ").replace("-", " ").split()
    if "white" in words:
        color = chess.WHITE
    elif "black" in words:
        color = chess.BLACK
    else:
        return None
    for name, kind in PIECES.items():
        if name in words:
            return chess.Piece(kind, color)
    return None


def select_corners(image, name):
    points = []
    window = f"{name}: a8, h8, h1, a1 | Enter confirm | R reset"
    display = image.copy()

    def redraw():
        display[:] = image
        for i, (x, y) in enumerate(points):
            cv2.circle(display, (x, y), 7, (0, 255, 0), -1)
            cv2.putText(display, ["a8", "h8", "h1", "a1"][i], (x+8, y-8),
                        cv2.FONT_HERSHEY_SIMPLEX, .8, (0, 255, 0), 2)
        cv2.imshow(window, display)

    def click(event, x, y, flags, userdata):
        if event == cv2.EVENT_LBUTTONDOWN and len(points) < 4:
            points.append((x, y))
            redraw()

    cv2.namedWindow(window, cv2.WINDOW_NORMAL)
    cv2.setMouseCallback(window, click)
    redraw()
    print(f"\n{name}: click the PLAYING GRID corners a8, h8, h1, a1 (not wooden frame).")
    while True:
        key = cv2.waitKey(30) & 0xFF
        if key in (ord("r"), ord("R")):
            points.clear()
            redraw()
        elif key in (10, 13) and len(points) == 4:
            break
        elif key == 27:
            cv2.destroyWindow(window)
            raise RuntimeError("Corner selection cancelled")
    cv2.destroyWindow(window)
    return np.float32(points)

def corners_for_camera(image, name, output, recalibrate=False):
    """Reuse saved manual calibration, or request four corners when needed."""
    cache = output / f"{name}_calibration.json"
    h, w = image.shape[:2]
    if cache.exists() and not recalibrate:
        try:
            saved = json.loads(cache.read_text(encoding="utf-8"))
            if saved.get("image_size") == [w, h]:
                corners = np.float32(saved["corners"])
                if corners.shape == (4, 2):
                    print(f"{name}: using saved board calibration ({cache})")
                    return corners
            print(f"{name}: saved calibration image size differs; recalibrating")
        except (OSError, ValueError, KeyError, TypeError):
            print(f"{name}: calibration file unreadable; recalibrating")

    corners = select_corners(image, name)
    cache.write_text(json.dumps({"image_size": [w, h],
                                 "corners": np.asarray(corners).tolist()}, indent=2),
                     encoding="utf-8")
    print(f"{name}: calibration saved to {cache}")
    return np.float32(corners)


def square_at(x, y):
    if not (0 <= x < SIZE and 0 <= y < SIZE):
        return None
    return chess.square(int(x // 100), 7 - int(y // 100))


def nearest_squares(x, y, radius=0.68):
    """Possible base squares, with normalized distance to square centre.

    Allow a small margin beyond the nearest square: bounding-box bottoms can
    shift due to shadows, occlusion and tilted pieces. The candidate list is
    kept for diagnostics, not silently discarded.
    """
    choices = []
    for row in range(8):
        for col in range(8):
            dist = float(np.hypot((x - (col + .5)*100)/100,
                                  (y - (row + .5)*100)/100))
            if dist <= radius:
                choices.append((chess.square(col, 7-row), dist))
    return sorted(choices, key=lambda item: item[1])


def write_csv(path, rows, columns):
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def process_camera(path, name, model, output, threshold, base_offset):
    image = cv2.imread(str(path))
    if image is None:
        raise FileNotFoundError(f"Cannot read {path}")
    corners = corners_for_camera(image, name, output)
    dst = np.float32([[0, 0], [SIZE, 0], [SIZE, SIZE], [0, SIZE]])
    matrix = cv2.getPerspectiveTransform(corners, dst)
    warped = cv2.warpPerspective(image, matrix, (SIZE, SIZE))
    cv2.imwrite(str(output / f"{name}_straightened.jpg"), warped)

    results = model(image, verbose=False)
    cv2.imwrite(str(output / f"{name}_detections.jpg"),
                results[0].plot(conf=True, labels=True))
    overlay = warped.copy()
    for n in range(1, 8):
        cv2.line(overlay, (n*100, 0), (n*100, SIZE), (0, 255, 255), 1)
        cv2.line(overlay, (0, n*100), (SIZE, n*100), (0, 255, 255), 1)
    for rank in range(8):
        for file in range(8):
            cv2.putText(overlay, chess.square_name(chess.square(file, 7-rank)),
                        (file*100+5, rank*100+20),
                        cv2.FONT_HERSHEY_SIMPLEX, .42, (0, 255, 255), 1)

    raw = []
    for result in results:
        for box in result.boxes:
            conf = float(box.conf[0])
            if conf < threshold:
                continue
            cls = int(box.cls[0])
            label = model.names[cls]
            piece = parse_piece(label)
            if piece is None:
                print(f"WARNING: unknown YOLO label {label!r}")
                continue
            x1, y1, x2, y2 = map(float, box.xyxy[0].tolist())
            # Offset is a fraction of box height above its bottom (0 = bottom).
            px = (x1+x2)/2
            py = y2 - base_offset*(y2-y1)
            bx, by = cv2.perspectiveTransform(
                np.float32([[[px, py]]]), matrix)[0, 0]
            candidates = nearest_squares(float(bx), float(by))
            record = dict(id=len(raw), piece=piece, confidence=conf,
                          x=float(bx), y=float(by), candidates=candidates,
                          nearest=square_at(float(bx), float(by)))
            raw.append(record)
            if 0 <= bx < SIZE and 0 <= by < SIZE:
                cv2.circle(overlay, (round(float(bx)), round(float(by))),
                           5, (0, 0, 255), -1)
                label_text = f"{record['id']}:{piece.symbol()}"
                cv2.putText(overlay, label_text,
                            (max(0, round(float(bx))-10), max(12, round(float(by))-9)),
                            cv2.FONT_HERSHEY_SIMPLEX, .45, (0, 0, 255), 2)

    cv2.imwrite(str(output / f"{name}_square_debug.jpg"), overlay)
    rows = []
    for d in raw:
        rows.append(dict(id=d['id'], piece=d['piece'].symbol(),
                         confidence=round(d['confidence'], 4),
                         board_x=round(d['x'], 1), board_y=round(d['y'], 1),
                         nearest_square=chess.square_name(d['nearest']) if d['nearest'] is not None else "OUTSIDE",
                         candidate_squares=";".join(chess.square_name(s) for s, _ in d['candidates'])))
    write_csv(output / f"{name}_raw_detections.csv", rows,
              ["id", "piece", "confidence", "board_x", "board_y", "nearest_square", "candidate_squares"])
    print(f"{name}: {len(raw)} detections above confidence threshold")
    return raw


def assign_squares(raw, other_raw=None, agreement_bonus=0.28):
    """Globally assign detections to squares, using cross-view support.

    Each detection gets at most one square and each square at most one detection
    per camera. Dummy columns allow detections to remain unused.
    """
    n = len(raw)
    if not n:
        return {}
    scores = np.full((n, 64 + n), -1e5, dtype=float)
    scores[:, 64:] = 0.0  # dummy slots for unassigned detections
    for i, d in enumerate(raw):
        for sq, dist in d['candidates']:
            base = d['confidence'] * max(0.05, 1 - 0.45 * dist)
            support = 0.0
            if other_raw:
                for o in other_raw:
                    if o['piece'] != d['piece']:
                        continue
                    for osq, odist in o['candidates']:
                        if osq == sq:
                            support = max(support, agreement_bonus * o['confidence']
                                          * max(0.05, 1 - 0.45 * odist))
            scores[i, sq] = base + support
    rows, cols = linear_sum_assignment(-scores)
    assigned = {}
    for i, sq in zip(rows, cols):
        if sq >= 64 or scores[i, sq] <= 0:
            continue
        d = raw[i]
        distance = dict(d['candidates'])[sq]
        assigned[sq] = dict(piece=d['piece'], confidence=d['confidence'],
                            distance=distance, score=scores[i, sq], id=d['id'])
    return assigned

def open_camera(index, width, height):
    cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)  # Windows; fallback for other platforms
    if not cap.isOpened():
        cap.release()
        cap = cv2.VideoCapture(index)
    if not cap.isOpened():
        raise RuntimeError(f"Could not open webcam {index}. Close other apps using it, or try another camera index")
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    return cap


def draw_preview(frame, corners):
    view = frame.copy()
    if corners is not None:
        polygon = np.round(corners).astype(np.int32)
        cv2.polylines(view, [polygon], True, (0, 255, 0), 2)
        for name, pt in zip(("a8", "h8", "h1", "a1"), polygon):
            x, y = map(int, pt)
            cv2.circle(view, (x, y), 5, (0, 255, 0), -1)
            cv2.putText(view, name, (x + 7, y - 7), cv2.FONT_HERSHEY_SIMPLEX,
                        0.65, (0, 255, 0), 2)
    cv2.rectangle(view, (0, 0), (min(view.shape[1]-1, 650), 39), (20, 20, 20), -1)
    cv2.putText(view, "Use dashboard buttons to capture or calibrate", (12, 27),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
    return view


def load_live_corners(frame, name, output):
    cache = output / f"{name}_calibration.json"
    if not cache.exists():
        return None
    try:
        saved = json.loads(cache.read_text(encoding="utf-8"))
        h, w = frame.shape[:2]
        corners = np.asarray(saved["corners"], dtype=np.float32)
        if saved.get("image_size") == [w, h] and corners.shape == (4, 2):
            return corners
    except (ValueError, KeyError, TypeError, OSError):
        pass
    return None


def combine_frame_votes(observations, frame_count):
    """Combine per-camera votes, then solve king identities across the board.

    Square occupancy remains determined by repeated camera observations.
    King correction only changes identity on an already occupied square and
    requires actual king votes; it never invents a piece or a location.
    """
    votes = defaultdict(lambda: defaultdict(float))
    counts = defaultdict(lambda: defaultdict(int))
    cameras = defaultdict(lambda: defaultdict(set))
    seen = defaultdict(set)
    for frame_number, camera_number, assignments in observations:
        for sq, det in assignments.items():
            piece = det["piece"]
            weight = det["confidence"] * max(0.3, 1 - 0.35 * det["distance"])
            votes[sq][piece] += weight
            counts[sq][piece] += 1
            cameras[sq][piece].add(camera_number)
            seen[sq].add((frame_number, camera_number))

    min_seen = frame_count  # at least half of all 2*frame_count observations
    occupied = {sq for sq in chess.SQUARES if len(seen[sq]) >= min_seen}
    merged = {}
    for sq in occupied:
        merged[sq] = max(votes[sq], key=lambda p: (votes[sq][p], counts[sq][p]))

    changes = defaultdict(list)
    warnings = []
    # Choose one king location per colour from all genuine king votes.
    # We compare the cost of assigning the king at each candidate square,
    # including the non-king alternatives at other king-candidate squares.
    for color, label in ((chess.WHITE, "White"), (chess.BLACK, "Black")):
        king = chess.Piece(chess.KING, color)
        candidates = [sq for sq in occupied if king in votes[sq]]
        if not candidates:
            warnings.append(f"{label}: no king votes on occupied squares; cannot correct")
            continue

        def best_nonking(sq):
            alternatives = [p for p in votes[sq] if p != king]
            return (max(alternatives, key=lambda p: votes[sq][p])
                    if alternatives else None)

        def candidate_strength(sq):
            # Prefer repeated king detections from both independent cameras.
            # Account for the evidence lost by replacing the strongest
            # alternative at this square with the king.
            alternative = best_nonking(sq)
            margin = votes[sq][king] - (votes[sq][alternative] if alternative else 0)
            return (margin + 0.50 * len(cameras[sq][king])
                    + 0.10 * counts[sq][king])

        best = max(candidates, key=candidate_strength)
        king_count = counts[best][king]
        camera_count = len(cameras[best][king])
        # At least two independent observations, and preferably two cameras.
        # If evidence is weak, keep the ordinary vote and report uncertainty.
        strong = king_count >= 2 and (camera_count == 2 or king_count >= 3)
        if not strong:
            warnings.append(f"{label}: king evidence too weak to force a correction "
                            f"(best {chess.square_name(best)}: {king_count} votes, "
                            f"{camera_count} camera(s))")
            # Still remove duplicate king identities if non-king evidence exists.
            existing = [sq for sq in occupied if merged[sq] == king]
            if len(existing) > 1:
                keeper = max(existing, key=candidate_strength)
                for sq in existing:
                    if sq != keeper and best_nonking(sq) is not None:
                        previous = merged[sq]
                        merged[sq] = best_nonking(sq)
                        changes[sq].append("duplicate_king_resolved")
            continue

        # The chosen king must replace any other same-colour king. For a
        # rejected king, use actual non-king votes if present; otherwise keep
        # the occupied square but mark it unresolved instead of deleting it.
        for sq in occupied:
            if sq == best or merged[sq] != king:
                continue
            alternative = best_nonking(sq)
            if alternative is not None:
                merged[sq] = alternative
                changes[sq].append("duplicate_king_resolved")
            else:
                # No supported alternative: don't invent its identity.
                warnings.append(f"{label}: additional king-only detection on "
                                f"{chess.square_name(sq)}; manual review needed")
        if merged[best] != king:
            merged[best] = king
            changes[best].append("king_constraint_correction")
        print(f"{label} king: {chess.square_name(best)} "
              f"({king_count} king votes, {camera_count} cameras)")

    report = []
    for sq in chess.SQUARES:
        options = votes.get(sq, {})
        ordered = sorted(options, key=lambda p: (options[p], counts[sq][p]), reverse=True)
        selected = merged.get(sq)
        status = ("+".join(changes[sq]) if changes[sq] else
                  "voted" if selected else
                  "insufficient_observations" if ordered else "empty")
        report.append(dict(
            square=chess.square_name(sq),
            observations=len(seen[sq]),
            final_piece=selected.symbol() if selected else "",
            winning_votes=counts[sq][selected] if selected else 0,
            winning_weight=round(options.get(selected, 0), 3) if selected else 0,
            alternatives="; ".join(
                f"{p.symbol()}:{counts[sq][p]} votes/{options[p]:.2f} weight/"
                f"{len(cameras[sq][p])} cameras" for p in ordered),
            status=status))

    for message in warnings:
        print("WARNING:", message)
    return merged, report


def export_position(frames, model, output, confidence, base_offset):
    observations = []
    for frame_number, (frame1, frame2) in enumerate(frames, 1):
        print(f"Processing frame pair {frame_number}/{len(frames)}...")
        paths = [output / "view1.jpg", output / "view2.jpg"]
        for frame, path in zip((frame1, frame2), paths):
            if not cv2.imwrite(str(path), frame):
                raise RuntimeError(f"Could not save capture to {path}")
        raw1 = process_camera(paths[0], "camera1", model, output,
                              confidence, base_offset)
        raw2 = process_camera(paths[1], "camera2", model, output,
                              confidence, base_offset)
        first = assign_squares(raw1, raw2)
        second = assign_squares(raw2, raw1)
        observations.append((frame_number, 1, first))
        observations.append((frame_number, 2, second))

    merged, report = combine_frame_votes(observations, len(frames))
    write_csv(output / "combined_report.csv", report, list(report[0]))
    board = chess.Board(None)
    for square, piece in merged.items():
        board.set_piece_at(square, piece)
    # Camera images cannot determine turn, castling rights or en passant.
    fen = board.board_fen() + " w - - 0 1"
    (output / "raw_detection.fen").write_text(fen + "\n", encoding="utf-8")
    (output / "detected_board.svg").write_text(
        chess.svg.board(board=board, size=800), encoding="utf-8")
    print("\nDetected position:", fen)
    for color, name in ((chess.WHITE, "White"), (chess.BLACK, "Black")):
        count = sum(p.piece_type == chess.KING and p.color == color
                    for p in merged.values())
        if count != 1:
            print(f"WARNING: {name} king count = {count} (expected 1)")
    if not board.is_valid():
        print("WARNING: position fails chess validity checks; inspect combined_report.csv")
    print("Saved raw_detection.fen, detected_board.svg, combined_report.csv")
    return board




def camera_to_engine(board, orientation):
    """Map camera rank coordinates to standard chess coordinates."""
    if orientation != "reversed":
        return board.copy(stack=False)
    converted = chess.Board(None)
    for square, piece in board.piece_map().items():
        converted.set_piece_at(chess.square_mirror(square), piece)
    return converted


def occupancy_signature(board):
    """Occupancy and piece colour, deliberately ignoring uncertain piece types."""
    return tuple((sq, board.piece_at(sq).color) for sq in chess.SQUARES
                 if board.piece_at(sq) is not None)


def starting_layout(observed):
    """Recognise either orientation of a complete, standard starting layout.

    Does not rely on YOLO's king/queen/rook/bishop classification, only occupied
    squares and their detected colours. An explicit user confirmation is required.
    """
    normal = chess.Board()
    reversed_board = chess.Board(None)
    for sq, piece in normal.piece_map().items():
        reversed_board.set_piece_at(chess.square_mirror(sq), piece)
    for label, candidate in (("standard", normal), ("reversed", reversed_board)):
        if occupancy_signature(observed) == occupancy_signature(candidate):
            return label, candidate
    return None, None



def manual_initial_corrections(board):
    """Optional human correction before memory is established."""
    print("Initial board correction (optional). Enter a square and piece, e.g. e1 k")
    print("Pieces: K Q R B N P = white, k q r b n p = black, . = empty")
    print("Press Enter alone to finish. These changes apply only to the starting capture.")
    corrected = board.copy(stack=False)
    while True:
        entry = input("Correction [square piece], or Enter: ").strip()
        if not entry:
            return corrected
        parts = entry.split()
        if len(parts) != 2 or parts[0] not in chess.SQUARE_NAMES or parts[1] not in "KQRBNPkqrbnp.":
            print("Example: e1 k  (black king on e1). Try again.")
            continue
        square = chess.parse_square(parts[0])
        corrected.set_piece_at(square, None if parts[1] == "." else chess.Piece.from_symbol(parts[1]))
        print(parts[0], "now contains", parts[1])


def write_board_outputs(board, output):
    (output / "detected_board.svg").write_text(
        chess.svg.board(board=board, size=800), encoding="utf-8")


def confirmed_start(observed):
    label, candidate = starting_layout(observed)
    #return candidate, "confirmed_standard_" + label #bypassed input
    if candidate is None:
        return observed, "not_standard"
    print("\nComplete starting layout detected (" + label + " orientation).")
    print("This can correct mistaken king/queen/bishop labels using the starting setup.")
    while True:
        answer = "y"#input("Is this a NEW game in the usual starting arrangement? [y/n]: ").strip().lower()
        print("starting new game assumed standard starting position")
        if answer in ("y", "yes"):
            return candidate, "confirmed_standard_" + label
        if answer in ("n", "no"):
            return observed, "declined"
        print("Please enter y or n.")


def occupancy_difference(expected, observed):
    """Count square occupancy/colour disagreements; piece types are unreliable."""
    exp = {sq: p.color for sq, p in expected.piece_map().items()}
    obs = {sq: p.color for sq, p in observed.piece_map().items()}
    return sorted(sq for sq in set(exp) | set(obs) if exp.get(sq) != obs.get(sq))


def legal_candidates(observed, tracked, pending=None):
    """Rank one-ply legal successors, allowing up to two erroneous squares.

    A matching occupancy is evidence, NOT permission to command a robot.
    An imperfect match always needs human confirmation.
    """
    choices = []
    for move in tracked.legal_moves:
        candidate = tracked.copy(stack=False)
        candidate.push(move)
        errors = occupancy_difference(candidate, observed)
        if len(errors) <= 2:
            choices.append((len(errors), move, candidate, errors))
    choices.sort(key=lambda item: (item[0], item[1].uci()))
    return choices


def resolve_change(observed, tracked, pending=None):
    """Return (position, reason, move, details) or a safe unresolved result."""
    same_errors = occupancy_difference(tracked, observed)
    choices = legal_candidates(observed, tracked, pending)
    exact = [item for item in choices if item[0] == 0]
    if len(exact) == 1 and same_errors:
        _, move, candidate, _ = exact[0]
        return candidate, 'unique_legal_move', move, choices
    if len(exact) > 1:
        return None, 'ambiguous_exact_moves', None, choices
    # A stable board may have a false positive/negative. Do not interpret
    # one stray pawn as a move merely because a move could also fit.
    if not same_errors:
        return tracked.copy(stack=False), 'unchanged_occupancy', None, choices
    return None, 'requires_review', None, choices


def ask_recovery(tracked, observed, choices, orientation):
    """Operator recovery for imperfect detections; never auto-approve them."""
    def physical(sq):
        return chess.square_name(chess.square_mirror(sq) if orientation == 'reversed' else sq)

    print('\nUNCERTAIN DETECTION — no robot instruction will be issued.')
    print('Differences from last verified board:',
          ', '.join(physical(sq) for sq in occupancy_difference(tracked, observed)))
    print('Possible legal moves (camera squares):')
    for idx, (errors, move, _board, mismatches) in enumerate(choices[:8], 1):
        print(f'  {idx}. {physical(move.from_square)} -> {physical(move.to_square)}'
              f' ({tracked.san(move)}), unexplained squares: {errors}'
              + (f" [{', '.join(physical(sq) for sq in mismatches)}]" if mismatches else ''))
    print('Press Enter to RETRY a fresh capture (safe default).')
    print('Type 0 to confirm NO MOVE occurred (retain previous board).')
    print('Type a candidate number to CONFIRM the actual physical move.')
    print('Or type a legal UCI move such as e2e4 (engine coordinates).')
    answer = input('Recovery choice: ').strip().lower()
    if not answer:
        return None, 'retry_requested', None
    if answer == '0':
        return tracked.copy(stack=False), 'operator_confirmed_no_move', None
    if answer.isdigit() and 1 <= int(answer) <= min(len(choices), 8):
        _, move, candidate, _ = choices[int(answer)-1]
        return candidate, 'operator_confirmed_move', move
    try:
        move = chess.Move.from_uci(answer)
        if move in tracked.legal_moves:
            candidate = tracked.copy(stack=False)
            candidate.push(move)
            print('WARNING: manually selected legal move; confirm it matches the real board.')
            confirmation = input('Accept this move? [y/N]: ').strip().lower()
            if confirmation == 'y':
                return candidate, 'operator_confirmed_uci', move
    except ValueError:
        pass
    return None, 'recovery_cancelled', None


def save_memory_report(output, status, raw_board, resolved_board=None):
    info = {"status": status, "raw_piece_placement": raw_board.board_fen(),
            "resolved_piece_placement": resolved_board.board_fen() if resolved_board else None}
    (output / "memory_report.json").write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")


def describe_move(board, move):
    if board.is_castling(move):
        kind = "castling_kingside" if chess.square_file(move.to_square) > chess.square_file(move.from_square) else "castling_queenside"
    elif board.is_en_passant(move):
        kind = "en_passant"
    elif board.is_capture(move):
        kind = "capture"
    else:
        kind = "move"
    return kind


class RobotController:
    """In-session legal-move tracking. No automatic robot actuation."""
    def __init__(self, output, engine_path, robot_color, initial_turn, elo, think_time, castling):
        self.output = output
        self.engine_path = engine_path
        self.robot_color = robot_color
        self.initial_turn = initial_turn
        self.elo = elo
        self.think_time = think_time
        self.castling = castling
        self.tracked = None
        self.pending = None
        self.engine = None
        self.sequence = 0
        self.start_confirmed = False
        self.orientation = "standard"
        self.review_signature = None

    def close(self):
        if self.engine is not None:
            self.engine.quit()
            self.engine = None

    def reset(self):
        self.tracked = None
        self.pending = None
        self.start_confirmed = False
        self.orientation = "standard"
        self.review_signature = None
        self.publish("reset", "Tracking reset; next capture establishes a new starting position.")

    def publish(self, status, message, move=None):
        payload = {"status": status, "message": message,
                   "robot_color": "white" if self.robot_color else "black",
                   "side_to_move": ("white" if self.tracked.turn else "black") if self.tracked else None,
                   "observed_fen": self.tracked.fen() if self.tracked else None,
                   "sequence": self.sequence, "move": move}
        # Write JSON atomically so downstream readers never see a partial command.
        tmp = self.output / "robot_move.json.tmp"
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.output / "robot_move.json")
        lines = ["Status: " + status, "Message: " + message]
        if move:
            lines += ["Piece: " + move["piece"], "From: " + move["from"],
                      "To: " + move["to"], "Notation: " + move["san"],
                      "UCI: " + move["uci"], "Move type: " + move["move_type"],
                      "Promotion: " + (move["promotion"] or "none")]
            move_callback.emit(move["uci"], move["move_type"])
        (self.output / "robot_move.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        print("ROBOT:", status, "-", message)


    def setup_engine(self):
        if self.engine is None:
            self.engine = chess.engine.SimpleEngine.popen_uci(str(self.engine_path))
            options = self.engine.options
            if self.elo is not None:
                if "UCI_LimitStrength" not in options or "UCI_Elo" not in options:
                    raise RuntimeError("Stockfish does not support UCI_Elo / UCI_LimitStrength")
                setting = options["UCI_Elo"]
                if ((setting.min is not None and self.elo < setting.min) or
                    (setting.max is not None and self.elo > setting.max)):
                    raise RuntimeError(f"Requested Elo {self.elo} outside engine range {setting.min}-{setting.max}")
                self.engine.configure({"UCI_LimitStrength": True, "UCI_Elo": self.elo})
            elif "UCI_LimitStrength" in options:
                self.engine.configure({"UCI_LimitStrength": False})

    def on_capture(self, observed):
        raw_observed = observed
        if self.tracked is None:
            observed, origin = confirmed_start(observed)
            if not origin.startswith("confirmed_standard"):
                observed = manual_initial_corrections(observed)
                origin += "_manual_review"
            self.start_confirmed = origin.startswith("confirmed_standard")
            if origin == "confirmed_standard_reversed":
                self.orientation = "reversed"
            else:
                self.orientation = "standard"
            save_memory_report(self.output, origin, raw_observed, observed)
            observed = camera_to_engine(observed, self.orientation)
            if (len(observed.pieces(chess.KING, chess.WHITE)) != 1 or
                len(observed.pieces(chess.KING, chess.BLACK)) != 1):
                self.publish("invalid_position", "Missing or duplicate king; confirm starting layout or correct detection. No move issued.")
                return
            self.tracked = chess.Board(observed.board_fen() + " " +
                                       ("w" if self.initial_turn else "b") +
                                       " " + self.castling + " - 0 1")
            if not self.tracked.is_valid():
                self.tracked = None
                self.publish("invalid_initial_position", "Initial turn/castling settings conflict with board. Check orientation and settings.")
                return
            self.pending = None
        else:
            observed = camera_to_engine(observed, self.orientation)
            reconciled, reason, actual, choices = resolve_change(observed, self.tracked, self.pending)
            if reconciled is None:
                # First imperfect capture: request a fresh reading, without
                # blocking the UI or accidentally commanding the robot.
                signature = self.tracked.fen()
                if self.review_signature != signature:
                    self.review_signature = signature
                    save_memory_report(self.output, 'retry_needed_' + reason, raw_observed, self.tracked)
                    write_board_outputs(camera_to_engine(self.tracked, self.orientation), self.output)
                    self.publish('detection_retry', 'Uncertain detection. Verified board retained. Press SPACE again; no robot move issued.')
                    return
                # Repeated imperfect reading: human can choose a plausible move,
                # explicitly keep the old position, or request another capture.
                reconciled, reason, actual = ask_recovery(self.tracked, observed, choices, self.orientation)
                if reconciled is None:
                    save_memory_report(self.output, reason, raw_observed, self.tracked)
                    write_board_outputs(camera_to_engine(self.tracked, self.orientation), self.output)
                    self.publish('detection_retry', 'No move accepted. Press SPACE to retry; no robot move issued.')
                    return
            self.review_signature = None
            if actual is not None:
                if self.pending is not None and self.tracked.turn == self.robot_color and actual != self.pending:
                    save_memory_report(self.output, 'unexpected_robot_move', raw_observed, self.tracked)
                    write_board_outputs(camera_to_engine(self.tracked, self.orientation), self.output)
                    self.publish('unexpected_robot_move', 'Physical move differs from robot recommendation. No new command.')
                    return
                print('Tracked move:', self.tracked.san(actual), '(' + reason + ')')
                self.tracked.push(actual)
                self.pending = None
            else:
                print('MEMORY: retained verified position (' + reason + ').')
            save_memory_report(self.output, reason, raw_observed, self.tracked)

        (self.output / "position.fen").write_text(self.tracked.fen() + "\n", encoding="utf-8")
        write_board_outputs(camera_to_engine(self.tracked, self.orientation), self.output)
        if self.tracked.is_game_over(claim_draw=True):
            self.publish("game_over", "Game is over; no move recommended.")
            progress_callback.emit("game over") #indicate game finished to handler thread
            return
        if self.tracked.turn != self.robot_color:
            self.publish("waiting_for_opponent", "It is the opponent's turn.")
            return
        if self.pending is not None:
            self.publish("awaiting_robot_move", "Previous recommendation still pending on the board.", self.make_move_data(self.pending))
            return
        try:
            self.setup_engine()
            result = self.engine.play(self.tracked, chess.engine.Limit(time=self.think_time))
            move = result.move
            if move is None or move not in self.tracked.legal_moves:
                self.publish("engine_no_move", "Stockfish did not return a legal move.")
                return
            self.pending = move
            self.sequence += 1
            self.publish("ready", "Robot move recommended; awaiting execution and next capture.", self.make_move_data(move))
        except (OSError, ValueError, RuntimeError, chess.engine.EngineError, chess.engine.EngineTerminatedError) as exc:
            self.publish("engine_error", str(exc))
            self.close()

    def make_move_data(self, move):
        piece = self.tracked.piece_at(move.from_square)
        after = self.tracked.copy()
        san = self.tracked.san(move)
        after.push(move)
        physical_from = chess.square_mirror(move.from_square) if self.orientation == "reversed" else move.from_square
        physical_to = chess.square_mirror(move.to_square) if self.orientation == "reversed" else move.to_square
        return {"piece": chess.piece_name(piece.piece_type),
                "color": "white" if piece.color else "black",
                "from": chess.square_name(physical_from),
                "to": chess.square_name(physical_to),
                "uci": move.uci(),
                "engine_from": chess.square_name(move.from_square),
                "engine_to": chess.square_name(move.to_square),
                "coordinate_system": "camera",
                "san": san, "move_type": describe_move(self.tracked, move),
                "promotion": chess.piece_name(move.promotion) if move.promotion else None,
                "check": after.is_check(), "checkmate": after.is_checkmate()}


def startup_settings(args):
    """Interactive setup, remembering only the Stockfish executable location."""
    # config_file = Path(__file__).resolve().with_name("chess_robot_settings.json")
    # saved_path = ""
    # if config_file.exists():
    #     try:
    #         saved_path = json.loads(config_file.read_text(encoding="utf-8")).get("engine", "")
    #     except (OSError, ValueError, TypeError):
    #         pass
    #
    # def choice(label, options, default):
    #     while True:
    #         value = input(f"{label} ({'/'.join(options)}) [{default}]: ").strip().lower() or default
    #         if value in options:
    #             return value
    #         print("Please enter " + " or ".join(options) + ".")
    #
    # print("\n" + "=" * 42)
    # print("         CHESS ROBOT SETUP")
    # print("=" * 42)
    # args.robot_color = choice("Robot colour", ("white", "black"), args.robot_color or "black") #replace with static reference
    # args.initial_turn = choice("Who moves first", ("white", "black"), args.initial_turn or "white") #replace with static reference
    # while True:
    #     default_elo = str(args.elo) if args.elo is not None else "1500"
    #     raw = input(f"Stockfish Elo (number, or 'full') [{default_elo}]: ").strip().lower() or default_elo #replace with static reference
    #     if raw == "full":
    #         args.elo = None
    #         break
    #     try:
    #         args.elo = int(raw)
    #         if args.elo > 0:
    #             break
    #     except ValueError:
    #         pass
    #     print("Enter a positive Elo number or 'full'.")
    #
    # default_path = str(args.engine) if args.engine else saved_path
    # while True:
    #     prompt = f"Stockfish executable path [{default_path}]: " if default_path else "Stockfish executable path: "
    #     raw = input(prompt).strip().strip('"') or default_path
    #     path = Path(raw).expanduser()
    #     if path.is_file():
    #         args.engine = path
    #         break
    #     print("File not found. Enter the full path to the Stockfish .exe file.")
    # try:
    #     config_file.write_text(json.dumps({"engine": str(args.engine)}, indent=2), encoding="utf-8")
    # except OSError as exc:
    #     print(f"Could not save engine path for next time: {exc}")
    # print("\nStarting dual-webcam chess detector...\n")
    args.robot_color = "white"
    args.initial_turn = "white"
    args.engine = Path("C:\\Users\\natha\\PycharmProjects\\ChessBot\\Python\\stockfish\\stockfish-windows-x86-64-universal.exe").expanduser()
    return args


def start_dashboard(output, command_queue, camera_frames, camera_lock):
    """Local dashboard: two camera feeds, real SVG board, status, and controls."""
    svg_path = output.resolve() / "detected_board.svg"
    move_path = output.resolve() / "robot_move.json"
    page = r"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Chess Robot Control</title><style>
:root{font-family:Segoe UI,Arial,sans-serif;color:#e9eef6;background:#111722}
*{box-sizing:border-box}body{margin:0}header{padding:16px 24px;border-bottom:1px solid #334052;display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
h1{font-size:21px;margin:0}main{max-width:1400px;margin:auto;padding:18px;display:grid;grid-template-columns:minmax(340px,1.15fr) minmax(300px,.85fr);gap:18px}
.panel{background:#1b2533;border:1px solid #344355;border-radius:14px;padding:16px;min-width:0}h2{font-size:16px;margin:0 0 12px}.board{display:block;width:min(100%,680px);aspect-ratio:1;margin:auto;background:#273448;border-radius:8px}
.cams{display:grid;grid-template-columns:1fr 1fr;gap:12px}.cam{width:100%;aspect-ratio:16/9;object-fit:contain;background:#101620;border-radius:8px}
.caption{color:#b2c0d1;font-size:12px;margin:6px 0 0}.status{padding:12px;border:1px solid #42546a;border-radius:10px;margin:14px 0;line-height:1.5}
button{border:1px solid #4b617a;border-radius:9px;padding:12px 14px;background:#26374c;color:#fff;font-weight:600;cursor:pointer}button:hover{background:#344b65}button.primary{background:#2473bc;border-color:#368bd6}button:disabled{opacity:.5;cursor:not-allowed}
.controls{display:flex;gap:9px;flex-wrap:wrap;margin-top:14px}.controls button{flex:1;min-width:130px}.kv{display:grid;grid-template-columns:120px 1fr;gap:8px;margin:12px 0;font-size:14px}.kv span:nth-child(odd){color:#b2c0d1}
.warning{color:#ffd39b}#move{font-size:24px;font-weight:700;margin:10px 0;overflow-wrap:anywhere}.muted{color:#b2c0d1;font-size:13px}
@media(max-width:950px){main{grid-template-columns:1fr}.cams{grid-template-columns:1fr 1fr}}@media(max-width:500px){.cams{grid-template-columns:1fr}}
</style></head><body><header><h1>♞ Chess Robot Control</h1><span id="headline">Waiting for first capture</span></header>
<main><section class="panel"><h2>Verified chessboard</h2><img class="board" id="board" alt="Verified chess position" src="/detected_board.svg"><p class="caption">Memory-corrected SVG — refreshed after every capture</p>
<div class="status"><strong id="status">Not started</strong><div id="message" class="muted">Capture the starting position to begin.</div></div>
<div class="kv"><span>Side to move</span><strong id="turn">—</strong><span>Robot colour</span><strong id="color">—</strong><span>Move number</span><strong id="sequence">—</strong></div>
<h2>Stockfish recommendation</h2><div id="move">—</div><div id="details" class="muted">No move recommended yet.</div>
<div class="controls"><button class="primary" data-action="capture">📷 Capture board</button><button data-action="reset">↻ New game / reset</button><button data-action="quit">Quit</button></div>
<p class="caption">For first-game confirmation and uncertain detections, follow prompts in the Python console. Robot commands are blocked until verification.</p>
</section><section class="panel"><h2>Live webcams</h2><div class="cams"><div><img class="cam" id="cam1" src="/camera1.jpg" alt="Camera 1"><p class="caption">Camera 1</p></div><div><img class="cam" id="cam2" src="/camera2.jpg" alt="Camera 2"><p class="caption">Camera 2</p></div></div>
<div class="controls"><button data-action="calibrate1">Calibrate camera 1</button><button data-action="calibrate2">Calibrate camera 2</button></div>
<p class="caption">Calibration opens the familiar corner-selection window. Click a8, h8, h1, a1, then Enter. You only need to calibrate when camera positions change.</p>
<p class="muted" id="feedback" role="status">Controls ready — click Capture board.</p></section></main>
<script>
const feedback = document.getElementById('feedback');
async function sendDashboardCommand(name) {
 feedback.textContent = 'Sending '+name+'...';
 console.log('Sending dashboard command:',name);
 try {
   const r = await fetch('/command?name='+encodeURIComponent(name), {method:'POST',cache:'no-store'});
   if (!r.ok) throw new Error('Server returned HTTP '+r.status);
   feedback.textContent = 'Requested: '+name+' — waiting for Python';
 } catch(e) {
   feedback.textContent = 'Command failed: '+e.message;
   console.error(e);
 }
}
document.querySelectorAll('button[data-action]').forEach(button => {
 button.addEventListener('click', () => sendDashboardCommand(button.dataset.action));
});
async function refresh(){
 try{const r=await fetch('/status?t='+Date.now());if(!r.ok)return;const d=await r.json();
 document.getElementById('status').textContent=(d.status||'not_started').replaceAll('_',' ');
 document.getElementById('message').textContent=d.message||'';
 document.getElementById('headline').textContent=d.status==='ready'?'Robot move ready':(d.side_to_move?d.side_to_move+' to move':'Awaiting board');
 document.getElementById('turn').textContent=d.side_to_move||'—';document.getElementById('color').textContent=d.robot_color||'—';document.getElementById('sequence').textContent=d.sequence??'—';
 const m=d.move;document.getElementById('move').textContent=m?(m.from+' → '+m.to+' ('+m.san+')'):'—';
 document.getElementById('details').textContent=m?('Piece: '+m.piece+' · Type: '+m.move_type+' · UCI: '+m.uci):'No new robot instruction.';
 }catch(e){}
 const t=Date.now();for(const i of [1,2])document.getElementById('cam'+i).src='/camera'+i+'.jpg?t='+t;
 const next=new Image();next.onload=()=>{document.getElementById('board').src=next.src};next.src='/detected_board.svg?t='+t;
}
setInterval(refresh,900);refresh();
</script></body></html>"""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            route = self.path.split('?', 1)[0]
            if route == '/':
                content, mime = page.encode('utf-8'), 'text/html; charset=utf-8'
            elif route == '/detected_board.svg':
                if not svg_path.exists():
                    content = chess.svg.board(board=chess.Board(None), size=800).encode('utf-8')
                else:
                    content = svg_path.read_bytes()
                mime = 'image/svg+xml'
            elif route in ('/camera1.jpg', '/camera2.jpg'):
                with camera_lock:
                    content = camera_frames.get(route[1:], b'')
                if not content:
                    self.send_error(503, 'Waiting for webcam')
                    return
                mime = 'image/jpeg'
            elif route == '/status':
                try:
                    content = move_path.read_bytes()
                except OSError:
                    content = b'{}'
                mime = 'application/json'
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(content)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            try:
                self.wfile.write(content)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_POST(self):
            from urllib.parse import urlsplit, parse_qs
            parsed = urlsplit(self.path)
            name = parse_qs(parsed.query).get('name', [''])[0]
            if parsed.path != '/command' or name not in ('capture', 'reset', 'calibrate1', 'calibrate2', 'quit'):
                self.send_error(400)
                return
            print(f"DASHBOARD: received {name}", flush=True)
            command_queue.put(name)
            self.send_response(204)
            self.send_header('Content-Length', '0')
            self.end_headers()

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f'http://127.0.0.1:{server.server_port}/'

def main(progress_cb, move_cb, command_queue):
    #global callbacks to main GUI thread
    global progress_callback
    global move_callback
    progress_callback = progress_cb
    move_callback = move_cb

    #passed from the mian GUI thread to allow external access
    commands = command_queue

    progress_callback.emit("initialising detection interface...")

    parser = argparse.ArgumentParser(description="Two stationary webcams -> chess-aware FEN")
    parser.add_argument("--camera1", type=int, default=0)
    parser.add_argument("--camera2", type=int, default=1)
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=720)
    parser.add_argument("--model", default="chess-model-yolov8m.pt")
    parser.add_argument("--output", default="extracted-data-DualWebcam")
    parser.add_argument("--confidence", type=float, default=0.35)
    parser.add_argument("--base-offset", type=float, default=0.0)
    parser.add_argument("--frames", type=int, default=3, help="frame pairs per capture (default 3)")
    parser.add_argument("--engine", type=Path, default=None, help="Path to Stockfish executable")
    parser.add_argument("--robot-color", choices=["white", "black"], default=None)
    parser.add_argument("--initial-turn", choices=["white", "black"], default=None,
                        help="Whose turn it is when tracking starts")
    parser.add_argument("--elo", type=int, default=None,
                        help="Approximate Stockfish UCI Elo; omit for full strength")
    parser.add_argument("--think-time", type=float, default=1.0)
    parser.add_argument("--castling", default="-", help="Initial castling rights: -, KQkq, etc.")
    args = parser.parse_args()
    try:
        args = startup_settings(args) # CLI options set in here - change
    except (KeyboardInterrupt, EOFError):
        print("\nSetup cancelled.")
        return
    if args.think_time <= 0:
        parser.error("--think-time must be positive")
    if not __import__("re").fullmatch(r"-|K?Q?k?q?", args.castling):
        parser.error("--castling must be - or ordered subset of KQkq")
    if args.frames < 1:
        parser.error("--frames must be at least 1")
    if args.camera1 == args.camera2:
        parser.error("--camera1 and --camera2 must be different indices")
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    robot = RobotController(output, args.engine, args.robot_color == "white",
                            args.initial_turn == "white", args.elo,
                            args.think_time, args.castling)
    robot.publish("not_started", "Capture a board to start tracking.")
    model = YOLO(args.model)
    cap1 = open_camera(args.camera1, args.width, args.height)
    try:
        cap2 = open_camera(args.camera2, args.width, args.height)
    except Exception:
        cap1.release()
        raise
    corners1 = corners2 = None
    #commands = queue.Queue() #removed as queue now passed in as parameter
    camera_frames = {}
    camera_lock = threading.Lock()
    svg_server, svg_url = start_dashboard(output, commands, camera_frames, camera_lock)
    print("Chess Robot dashboard:", svg_url)
    print("Use the dashboard buttons; console prompts are still used for confirmations/recovery.")
    webbrowser.open(svg_url)
    progress_callback.emit("waiting for move recomendation...")
    try:
        while True:
            ok1, frame1 = cap1.read()#True, cv2.imread("extracted-data-DualWebcam/test-7.jpeg")#
            ok2, frame2 = cap2.read()#True, cv2.imread("extracted-data-DualWebcam/test-7.jpeg")#
            if not ok1 or not ok2:
                print("WARNING: a webcam frame was unavailable; check USB connection")
                key = cv2.waitKey(100) & 0xFF
                if key in (ord("q"), ord("Q"), 27):
                    break
                continue
            if corners1 is None:
                corners1 = load_live_corners(frame1, "camera1", output)
            if corners2 is None:
                corners2 = load_live_corners(frame2, "camera2", output)
            # Publish compressed previews to the browser; no separate OpenCV preview windows.
            if not hasattr(main, '_last_preview') or time.monotonic() - main._last_preview > 0.22:
                previews = (draw_preview(frame1, corners1), draw_preview(frame2, corners2))
                encoded = {}
                for index, preview in enumerate(previews, 1):
                    small = cv2.resize(preview, (640, 360))
                    ok, jpeg = cv2.imencode('.jpg', small, [cv2.IMWRITE_JPEG_QUALITY, 75])
                    if ok:
                        encoded[f'camera{index}.jpg'] = jpeg.tobytes()
                with camera_lock:
                    camera_frames.update(encoded)
                main._last_preview = time.monotonic()
            try:
                action = commands.get_nowait()
            except queue.Empty:
                action = None
            if action is not None:
                print(f"DASHBOARD: processing {action}", flush=True)
            key = {'capture': 32, 'reset': ord('r'), 'calibrate1': ord('1'),
                   'calibrate2': ord('2'), 'quit': ord('q')}.get(action, -1)
            # Let OpenCV process calibration windows when they are open.
            cv2.waitKey(1)
            if key in (ord("q"), ord("Q"), 27):
                break
            elif key == ord("1"):
                corners1 = corners_for_camera(frame1.copy(), "camera1", output, True)
            elif key == ord("2"):
                corners2 = corners_for_camera(frame2.copy(), "camera2", output, True)
            elif key in (ord("r"), ord("R")):
                robot.reset()
            elif key == 32:
                progress_callback.emit("capture in progress...")
                if corners1 is None or corners2 is None:
                    print("Calibrate BOTH cameras first: press 1 and 2.")
                    continue
                print(f"\nCapturing {args.frames} frame pairs and voting on piece identities...")
                try:
                    frames = [(frame1.copy(), frame2.copy())]
                    for _ in range(args.frames - 1):
                        ok_a, next1 = cap1.read()#True, cv2.imread("extracted-data-DualWebcam/test-7.jpeg")#
                        ok_b, next2 = cap2.read()#True, cv2.imread("extracted-data-DualWebcam/test-7.jpeg")#
                        if not ok_a or not ok_b:
                            raise RuntimeError("A webcam frame was unavailable during capture")
                        frames.append((next1.copy(), next2.copy()))
                    robot.publish("capture_in_progress", "Detection underway; no new robot command is authorised.")
                    board = export_position(frames, model, output,
                                            args.confidence, args.base_offset)
                    robot.on_capture(board)
                    # Dashboard automatically refreshes the verified SVG and status.
                    print("Ready for another SPACE capture.")
                except Exception as exc:
                    robot.publish("capture_error", f"Detection failed: {exc}. No new robot command.")
                    if robot.tracked is not None:
                        write_board_outputs(camera_to_engine(robot.tracked, robot.orientation), output)
                    print(f"ERROR during detection: {exc}")
    finally:
        svg_server.shutdown()
        svg_server.server_close()
        robot.close()
        cap1.release()
        cap2.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
