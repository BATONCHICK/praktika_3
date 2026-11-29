"""Проверки CLI интерпретатора через реальные файлы."""

import json
import struct
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from src.assembler import (
    INSTRUCTION_SIZE,
    POPCNT_OPCODE,
    READ_OPCODE,
    decode_instruction,
    encode_program,
    parse_program,
)
from src.vm import VirtualMachine


PROJECT_ROOT = Path(__file__).resolve().parents[1]
COPY_CSV = PROJECT_ROOT / "examples" / "copy_array.csv"
POPCNT_CSV = PROJECT_ROOT / "examples" / "popcnt_demo.csv"
SOURCE_START = 256
DESTINATION_START = 288
PROGRAM_START = 0
WORD_SIZE = 4
EXPECTED_ARRAY = [17, 1024, 0, 262143, 255]
POPCNT_START = 256
EXPECTED_COUNTS = (0, 2, 3, 2, 8, 18)
VECTOR_START = 256
VECTOR_END = 275
VECTOR_FORMAT = "<5I"
SUCCESS = 0
RUNTIME_ERROR = 1
ARGUMENT_ERROR = 2


def run_interpreter(
    program: Path, dump: Path, start: int, end: int
) -> subprocess.CompletedProcess:
    """Запустить CLI штатной командой и захватить вывод."""
    return subprocess.run(
        [
            sys.executable, "-B", "-m", "src.interpreter",
            str(program), str(dump), str(start), str(end),
        ],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


class InterpreterCliTests(unittest.TestCase):
    """Проверки JSON-дампа, ошибок и демонстрационных программ."""

    def setUp(self) -> None:
        """Выделить временные пути для программы и JSON-дампа."""
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.workdir = Path(directory.name)
        self.program = self.workdir / "input program.bin"
        self.dump_file = self.workdir / "output memory.dump.json"

    def assemble(self, source: Path) -> bytes:
        """Создать бинарный файл штатным ассемблером и вернуть его байты."""
        assembler = subprocess.run(
            [str(PROJECT_ROOT / "run.sh"), str(source), str(self.program)],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(assembler.returncode, SUCCESS, assembler.stderr)
        return self.program.read_bytes()

    def test_copy_array_from_csv(self) -> None:
        """Исполнить пример и сравнить оба массива и сохранённый код."""
        program = self.assemble(COPY_CSV)
        width = WORD_SIZE * len(EXPECTED_ARRAY)
        end = DESTINATION_START + width - 1
        result = run_interpreter(
            self.program, self.dump_file, PROGRAM_START, end
        )
        self.assertEqual(result.returncode, SUCCESS, result.stderr)
        dump = json.loads(self.dump_file.read_text(encoding="utf-8"))

        expected = b"".join(
            value.to_bytes(WORD_SIZE, "little") for value in EXPECTED_ARRAY
        )
        contents = bytes(dump["memory"])
        self.assertLessEqual(len(program), SOURCE_START)
        self.assertEqual(dump["start"], PROGRAM_START)
        self.assertEqual(dump["end"], end)
        self.assertEqual(len(contents), end - PROGRAM_START + 1)
        self.assertEqual(contents[:len(program)], program)
        self.assertEqual(contents[SOURCE_START:SOURCE_START + width], expected)
        self.assertEqual(contents[DESTINATION_START:], expected)

    def test_popcnt_demo_from_csv(self) -> None:
        """Собрать и выполнить демонстрацию с шестью 32-битными результатами."""
        program = self.assemble(POPCNT_CSV)
        self.assertLessEqual(len(program), POPCNT_START)
        end = POPCNT_START + WORD_SIZE * len(EXPECTED_COUNTS) - 1
        result = run_interpreter(
            self.program, self.dump_file, POPCNT_START, end
        )
        self.assertEqual(result.returncode, SUCCESS, result.stderr)
        dump = json.loads(self.dump_file.read_text(encoding="utf-8"))
        expected = b"".join(
            count.to_bytes(WORD_SIZE, "little") for count in EXPECTED_COUNTS
        )
        self.assertEqual(
            dump, {"start": POPCNT_START, "end": end, "memory": list(expected)}
        )

    def assert_initial_vector(
        self, program: bytes, original: tuple[int, ...]
    ) -> None:
        """Сверить исходный вектор и последовательность команд вычисления."""
        expected_opcodes = (READ_OPCODE, POPCNT_OPCODE) * len(original)
        evaluation_size = len(expected_opcodes) * INSTRUCTION_SIZE
        initialization = program[:-evaluation_size]
        evaluation = program[-evaluation_size:]
        commands = (
            decode_instruction(evaluation[start:start + INSTRUCTION_SIZE])
            for start in range(0, len(evaluation), INSTRUCTION_SIZE)
        )
        actual_opcodes = tuple(command.opcode for command in commands)
        self.assertEqual(actual_opcodes, expected_opcodes)

        machine = VirtualMachine(initialization)
        machine.run()
        vector = bytes(machine.dump(VECTOR_START, VECTOR_END))
        self.assertEqual(struct.unpack(VECTOR_FORMAT, vector), original)

    def assert_neighboring_data(
        self, program: bytes, expected: tuple[int, ...]
    ) -> None:
        """Проверить ненулевые соседние байты и целостность кода."""
        guard_commands = (
            "load,r30,65535",
            "load,r31,252",
            "write,r30,r31",
            "load,r31,254",
            "write,r30,r31",
            "load,r31,276",
            "write,r30,r31",
        )
        guard_code = encode_program(parse_program(guard_commands))
        guarded_program = guard_code + program
        self.assertLessEqual(len(guarded_program), VECTOR_START - WORD_SIZE)
        machine = VirtualMachine(guarded_program)
        machine.run()
        code = bytes(machine.dump(PROGRAM_START, len(guarded_program) - 1))
        self.assertEqual(code, guarded_program)
        memory = machine.dump(VECTOR_START - WORD_SIZE, VECTOR_END + WORD_SIZE)
        actual = struct.unpack("<7I", bytes(memory))
        self.assertEqual(actual, (0xFFFFFFFF, *expected, 0xFFFF))

    def assert_popcnt_vector(
        self,
        filename: str,
        original: tuple[int, ...],
        expected: tuple[int, ...],
    ) -> None:
        """Собрать CSV, проверить выполнение и расшифровать дамп из CLI."""
        program = self.assemble(PROJECT_ROOT / "examples" / filename)
        self.assertLessEqual(len(program), VECTOR_START)
        result = run_interpreter(
            self.program, self.dump_file, VECTOR_START, VECTOR_END
        )
        self.assertEqual(result.returncode, SUCCESS, result.stderr)
        dump = json.loads(self.dump_file.read_text(encoding="utf-8"))
        dump_range = (dump["start"], dump["end"])
        self.assertEqual(dump_range, (VECTOR_START, VECTOR_END))
        self.assertEqual(
            struct.unpack(VECTOR_FORMAT, bytes(dump["memory"])), expected
        )
        self.assert_initial_vector(program, original)
        self.assert_neighboring_data(program, expected)

    def test_popcnt_vector_ordinary_values(self) -> None:
        """Перезаписать пять обычных значений их счётчиками битов."""
        self.assert_popcnt_vector(
            "popcnt_vector_1.csv", (1, 2, 3, 4, 5), (1, 1, 2, 1, 2)
        )

    def test_popcnt_vector_boundaries(self) -> None:
        """Перезаписать граничные значения от нуля до 18-битного максимума."""
        self.assert_popcnt_vector(
            "popcnt_vector_2.csv",
            (0, 255, 1024, 65535, 262143),
            (0, 8, 1, 16, 18),
        )

    def test_popcnt_vector_mixed_bits(self) -> None:
        """Перезаписать значения с разными расположениями единичных битов."""
        self.assert_popcnt_vector(
            "popcnt_vector_3.csv", (170, 85, 15, 128, 12345), (4, 4, 4, 1, 6)
        )

    def test_single_byte_range(self) -> None:
        """Сохранить ровно один байт по заданному ненулевому адресу."""
        self.program.write_bytes(bytes.fromhex("60 A1 10 00 00"))
        result = run_interpreter(self.program, self.dump_file, 1, 1)
        self.assertEqual(result.returncode, SUCCESS, result.stderr)
        data = json.loads(self.dump_file.read_text(encoding="utf-8"))
        self.assertEqual(data, {"start": 1, "end": 1, "memory": [161]})

    def test_invalid_range(self) -> None:
        """Отклонить неверный диапазон до чтения и записи файлов."""
        result = run_interpreter(self.program, self.dump_file, 8, 7)
        self.assertEqual(result.returncode, ARGUMENT_ERROR)
        self.assertIn("диапазон", result.stderr)
        self.assertFalse(self.dump_file.exists())

    def test_missing_binary(self) -> None:
        """Сообщить об ошибке чтения при отсутствии бинарного файла."""
        result = run_interpreter(self.program, self.dump_file, 0, 0)
        self.assertEqual(result.returncode, RUNTIME_ERROR)
        self.assertIn("Ошибка чтения", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(self.dump_file.exists())

    def test_execution_error_preserves_dump(self) -> None:
        """Оставить прежний дамп при ошибке исполнения программы."""
        self.program.write_bytes(bytes.fromhex("20 00 00 00 00 3F 00 00 00 00"))
        self.dump_file.write_text("previous", encoding="utf-8")
        result = run_interpreter(self.program, self.dump_file, 0, 9)
        self.assertEqual(result.returncode, RUNTIME_ERROR)
        self.assertIn("адрес команды 5", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.dump_file.read_text(encoding="utf-8"), "previous")

    def test_write_error(self) -> None:
        """Выдать понятную ошибку при недоступном выходном пути."""
        self.program.write_bytes(bytes.fromhex("20 00 00 00 00"))
        result = run_interpreter(self.program, self.workdir, 0, 0)
        self.assertEqual(result.returncode, RUNTIME_ERROR)
        self.assertIn("Ошибка записи", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_same_input_and_output(self) -> None:
        """Защитить исходную бинарную программу от замены JSON-дампом."""
        code = bytes.fromhex("20 00 00 00 00")
        self.program.write_bytes(code)
        result = run_interpreter(self.program, self.program, 0, 0)
        self.assertEqual(result.returncode, RUNTIME_ERROR)
        self.assertIn("совпадают", result.stderr)
        self.assertEqual(self.program.read_bytes(), code)
