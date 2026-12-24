import unittest

from app.stream_session import committable_prefix


class StreamCommitTests(unittest.TestCase):
    def test_commits_through_last_punctuation(self) -> None:
        text = "因为远离大陆，哺乳动物无法"
        self.assertEqual(committable_prefix(text), "因为远离大陆，")
        self.assertEqual(committable_prefix("因为远离大陆，哺乳动物，无法"), "因为远离大陆，哺乳动物，")

    def test_does_not_commit_without_punctuation(self) -> None:
        self.assertEqual(committable_prefix("因为远离大陆"), "")
        self.assertEqual(committable_prefix(""), "")

    def test_final_commits_everything(self) -> None:
        self.assertEqual(committable_prefix("因为远离大陆", final=True), "因为远离大陆")
        self.assertEqual(committable_prefix("的食草动物。", final=True), "的食草动物。")

    def test_latin_punctuation(self) -> None:
        self.assertEqual(committable_prefix("Hello world, how are"), "Hello world,")
        self.assertEqual(committable_prefix("Well done."), "Well done.")


if __name__ == "__main__":
    unittest.main()
