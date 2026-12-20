"""Cobrinha em Python. Use as setas e pressione Espaço para reiniciar."""

from dataclasses import dataclass, field
from random import choice

SIZE = 16
CELL = 24
DIRECTIONS = {"Up": (0, -1), "Down": (0, 1), "Left": (-1, 0), "Right": (1, 0)}


@dataclass
class Game:
    body: list = field(default_factory=lambda: [(7, 8), (6, 8), (5, 8)])
    direction: tuple = (1, 0)
    food: tuple | None = (11, 8)
    score: int = 0
    ended: bool = False

    def step(self, turn=None):
        if self.ended:
            return
        dx, dy = self.direction
        proposal = DIRECTIONS.get(turn)
        if proposal and proposal != (-dx, -dy):
            self.direction = proposal
        dx, dy = self.direction
        x, y = self.body[0]
        head = (x + dx, y + dy)
        growth = head == self.food
        if (not all(0 <= coordinate < SIZE for coordinate in head)
                or head in (self.body if growth else self.body[:-1])):
            self.ended = True
            return
        self.body.insert(0, head)
        if not growth:
            self.body.pop()
            return
        self.score += 1
        occupied = set(self.body)
        free = [(x, y) for y in range(SIZE) for x in range(SIZE) if (x, y) not in occupied]
        self.food = choice(free) if free else None
        self.ended = not free


def main():
    import tkinter as tk

    window = tk.Tk()
    window.title("Cobrinha")
    window.resizable(False, False)
    canvas = tk.Canvas(window, width=SIZE * CELL, height=SIZE * CELL, bg="#101722", highlightthickness=0)
    canvas.pack()
    game = Game()
    turn = None

    def key(event):
        nonlocal game, turn
        if event.keysym == "space":
            game, turn = Game(), None
        elif event.keysym in DIRECTIONS:
            turn = event.keysym

    def square(position, color):
        x, y = (coordinate * CELL for coordinate in position)
        canvas.create_rectangle(x + 2, y + 2, x + CELL - 2, y + CELL - 2, fill=color, outline="")

    def tick():
        nonlocal turn
        game.step(turn)
        turn = None
        canvas.delete("all")
        for index, position in enumerate(game.body):
            square(position, "#a4f3cb" if index == 0 else "#34d399")
        if game.food is not None:
            square(game.food, "#fbbf24")
        canvas.create_text(10, 10, anchor="nw", fill="#e6edf7", text=f"Pontos: {game.score}")
        if game.ended:
            message = "Vitória!" if game.food is None else "Fim de jogo"
            center = SIZE * CELL // 2
            canvas.create_rectangle(30, center - 29, SIZE * CELL - 30, center + 29, fill="#090d14", outline="#528bff")
            canvas.create_text(center, center, fill="#e6edf7", text=f"{message}  •  Espaço para jogar novamente")
        window.after(max(65, 145 - game.score * 4), tick)

    window.bind("<KeyPress>", key)
    window.focus_set()
    tick()
    window.mainloop()


if __name__ == "__main__":
    main()
