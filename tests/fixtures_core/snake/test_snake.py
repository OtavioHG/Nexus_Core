import unittest

from snake import Game, SIZE


class SnakeTest(unittest.TestCase):
    def test_eating_grows_and_places_food_off_the_body(self):
        game = Game(food=(8, 8))
        game.step()
        self.assertEqual((len(game.body), game.score), (4, 1))
        self.assertNotIn(game.food, game.body)

    def test_opposite_direction_is_ignored(self):
        game = Game()
        game.step("Left")
        self.assertEqual(game.body[0], (8, 8))

    def test_wall_ends_game(self):
        game = Game(body=[(SIZE - 1, 0)])
        game.step()
        self.assertTrue(game.ended)

    def test_occupied_segment_ends_game(self):
        game = Game(body=[(2, 1), (2, 2), (1, 2), (1, 1), (1, 0)], food=(7, 8))
        game.direction = (0, -1)
        game.step("Left")
        self.assertTrue(game.ended)

    def test_tail_cell_frees_on_same_turn(self):
        game = Game(body=[(2, 1), (2, 2), (1, 2), (1, 1)], food=(7, 8))
        game.direction = (0, -1)
        game.step("Left")
        self.assertFalse(game.ended)
        self.assertEqual(game.body[0], (1, 1))


if __name__ == "__main__":
    unittest.main()
