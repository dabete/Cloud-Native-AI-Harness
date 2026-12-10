"""20 fixed tasks with an answer a program can check.

Each check gets (final answer text, read_file) where read_file(name) returns the file's
text from the workers' shared workspace, or None if it doesn't exist.
"""

import json
import re


def says(number):
    """Passes if the final answer contains this number (ignoring thousands separators)."""
    def check(answer, read_file):
        text = re.sub(r"(?<=\d)[,\s   ](?=\d)", "", answer)
        return re.search(rf"(?<![\d.]){re.escape(str(number))}(?![\d])", text) is not None
    return check


def file_is(name, expected):
    """Passes if the file exists and, ignoring surrounding whitespace, equals expected."""
    def check(answer, read_file):
        content = read_file(name)
        return content is not None and content.strip() == expected
    return check


def file_lines(name, expected):
    def check(answer, read_file):
        content = read_file(name)
        return content is not None and [l.strip() for l in content.strip().splitlines()] == expected
    return check


def file_json(name, expected):
    def check(answer, read_file):
        try:
            return json.loads(read_file(name)) == expected
        except (TypeError, ValueError):
            return False
    return check


def both(*checks):
    return lambda answer, read_file: all(c(answer, read_file) for c in checks)


TASKS = [
    {"name": "add_large", "prompt": "What is 48213 + 91877? Use the add tool.",
     "check": says(140090)},
    {"name": "add_chain", "prompt": "Use the add tool to compute 17 + 25 + 33 + 41, one addition at a time.",
     "check": says(116)},
    {"name": "fibonacci_answer", "prompt": "Use run_python to compute the 20th Fibonacci number, where the 1st and 2nd are both 1.",
     "check": says(6765)},
    {"name": "fibonacci_file", "prompt": "Create a file t4_fib.txt containing only the 20th Fibonacci number, where the 1st and 2nd are both 1.",
     "check": file_is("t4_fib.txt", "6765")},
    {"name": "primes_below_1000", "prompt": "Use run_python to count how many prime numbers are below 1000.",
     "check": says(168)},
    {"name": "digit_sum", "prompt": "Use run_python to compute the sum of the digits of 2**100.",
     "check": says(115)},
    {"name": "write_exact", "prompt": "Write a file t7_hello.txt containing exactly: Hello, harness!",
     "check": file_is("t7_hello.txt", "Hello, harness!")},
    {"name": "write_lines", "prompt": "Write a file t8_numbers.txt with the numbers 1 to 10, one per line.",
     "check": file_lines("t8_numbers.txt", [str(i) for i in range(1, 11)])},
    {"name": "write_then_read", "prompt": "Create t9_a.txt containing 12 and t9_b.txt containing 30, then read both files back and tell me their sum.",
     "check": both(file_is("t9_a.txt", "12"), file_is("t9_b.txt", "30"), says(42))},
    {"name": "reverse_to_file", "prompt": "Use run_python to reverse the string 'durable execution', then write the reversed string to t10_reversed.txt.",
     "check": file_is("t10_reversed.txt", "noitucexe elbarud")},
    {"name": "power_of_two", "prompt": "Use run_python to compute 2 to the power of 32.",
     "check": says(4294967296)},
    {"name": "factorial", "prompt": "Use run_python to compute 15 factorial.",
     "check": says(1307674368000)},
    {"name": "sorted_lines", "prompt": "Create a file t13_colours.txt listing the colours red, green and blue, one per line, in alphabetical order.",
     "check": file_lines("t13_colours.txt", ["blue", "green", "red"])},
    {"name": "count_vowels", "prompt": "Use run_python to count the vowels (a, e, i, o, u) in the sentence 'The quick brown fox jumps over the lazy dog'.",
     "check": says(11)},
    {"name": "gcd", "prompt": "Use run_python to compute the greatest common divisor of 1071 and 462.",
     "check": says(21)},
    {"name": "json_file", "prompt": "Write a JSON file t16_user.json containing an object with name \"Ada\" and age 36 (a number).",
     "check": file_json("t16_user.json", {"name": "Ada", "age": 36})},
    {"name": "multiples_3_or_5", "prompt": "Use run_python to compute the sum of all multiples of 3 or 5 below 1000.",
     "check": says(233168)},
    {"name": "overwrite_file", "prompt": "Create t18_note.txt containing the word draft, then overwrite it so it contains only the word final.",
     "check": file_is("t18_note.txt", "final")},
    {"name": "median_to_file", "prompt": "Find the median of 19, 2, 73, 41, 56 and write only that number to t19_median.txt.",
     "check": file_is("t19_median.txt", "41")},
    {"name": "decimal_sum_to_file", "prompt": "Use the add tool to compute 1234.5 + 765.5, then write only the result to t20_sum.txt.",
     "check": lambda answer, read_file: (read_file("t20_sum.txt") or "").strip() in ("2000", "2000.0")},
]

assert len(TASKS) == 20
