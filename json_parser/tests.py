import json
import os
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.test.html import parse_html
from django.urls import reverse

from json_parser.services.json_parser import parse
from json_parser.services.scanner import JSONDepthError, JSONSyntaxError, MAX_DEPTH
from json_parser.views import MAX_JSON_FILE_BYTES, MAX_PASTED_JSON_BYTES

# Create your tests here.
class JsonParserTestCase(TestCase):

    def test_paste_label_and_textarea_are_inside_file_selection_wrapper(self):
        response = self.client.get(reverse("json_parser"))
        self.assertEqual(response.status_code, 200)

        def descendants(element):
            for child in element.children:
                if not isinstance(child, str):
                    yield child
                    yield from descendants(child)

        document = parse_html(response.content.decode())
        wrappers = [
            element for element in descendants(document)
            if dict(element.attributes).get("id") == "paste-json"
        ]
        self.assertEqual(len(wrappers), 1)
        paste_fields = [
            (element.name, dict(element.attributes))
            for element in descendants(wrappers[0])
        ]
        self.assertTrue(
            any(tag == "label" and attrs.get("for") == "json-input" for tag, attrs in paste_fields),
            "The paste label must be inside #paste-json.",
        )
        self.assertTrue(
            any(tag == "textarea" and attrs.get("id") == "json-input" for tag, attrs in paste_fields),
            "The JSON textarea must be inside #paste-json.",
        )

    def test_demo_renders_output_and_separate_status(self):
        response = self.client.get(reverse("json_parser"))

        self.assertContains(response, '<p id="parse-status" role="status" class="sr-only"></p>', html=True)
        self.assertContains(
            response,
            '<section id="parse-output" class="demo-output hidden" aria-labelledby="parse-output-heading">'
            '<h2 id="parse-output-heading" class="home-card-heading mb-2">Result</h2>'
            '<pre id="result"><code class="language-json"></code></pre></section>',
            html=True,
        )

    #def test_output(self):
        #print("This is the output: ", parse('{"name": "John", "sex": "male", "boolean": true, "null": null, "age": 30, "height": 1.75, "array": [1, 2, 3], "object": {"key": "value"}}'))

    def test_empty_input(self):
        with self.assertRaises(Exception) as context:
            parse("")
        self.assertEqual(str(context.exception), "Invalid JSON: Input is empty or contains only whitespace.")

    def test_only_string_input(self):
        with self.assertRaisesRegex(JSONSyntaxError, "JSON must start with an object or array"):
            parse("string")

    def test_whitespace_only_input(self):
        with self.assertRaisesRegex(JSONSyntaxError, "Unexpected end of input") as context:
            parse("   ")
        self.assertEqual((context.exception.line, context.exception.column), (1, 4))

    def test_nested_objects(self):
        json_string = '{"a": {"b": {"c": {"d": {"e": "value"}}}}}'
        self.assertEqual(parse(json_string), {"a": {"b": {"c": {"d": {"e": "value"}}}}})

    def test_nested_arrays(self):
        json_string = '[1, [2, [3, [4, [5]]]]]'
        self.assertEqual(parse(json_string), [1, [2, [3, [4, [5]]]]])

    def test_mixed_nested_structures(self):
        json_string = '{"a": [1, {"b": [2, {"c": 3}]}]}'
        self.assertEqual(parse(json_string), {"a": [1, {"b": [2, {"c": 3}]}]})

    def test_missing_comma(self):
        json_string = '{"key1": "value1" "key2": "value2"}'
        with self.assertRaisesRegex(JSONSyntaxError, "after the object value"):
            parse(json_string)

    def test_extra_characters(self):
        json_string = '{"object": "value"} "extra value"'
        with self.assertRaisesRegex(JSONSyntaxError, "Unexpected content after the closing"):
            parse(json_string)

    def test_numbers_for_leading_zeros(self):
        json_string = '{"Numbers cannot have leading zeroes": 013}'
        with self.assertRaisesRegex(JSONSyntaxError, "Leading zeros in number"):
            parse(json_string)

    def test_illegal_backslash(self):
        json_string = r'["Illegal backslash escape: \x15"]'
        with self.assertRaisesRegex(JSONSyntaxError, "Invalid string escape"):
            parse(json_string)

    def test_deeply_nested_arrays(self):
        json_string = "[" * (MAX_DEPTH + 1) + '"Too deep"' + "]" * (MAX_DEPTH + 1)
        with self.assertRaises(JSONDepthError) as context:
            parse(json_string)
        self.assertIn("Maximum depth exceeded. Maximum depth is 20.", str(context.exception))
    
    def test_deeply_nested_objects(self):
        json_string = '{"a":' * 21 + 'null' + '}' * 21
        with self.assertRaises(Exception) as context:
            parse(json_string)
        self.assertTrue("Maximum depth exceeded" in str(context.exception))
    
    def test_deeply_nested_combination(self):
        json_string = '{"a": [' * 10 + '{"b": [' * 10 + '"value"' + ']}' * 10 + ']' * 10
        with self.assertRaises(Exception) as context:
            parse(json_string)
        self.assertTrue("Maximum depth exceeded" in str(context.exception))

    def test_tab_character_in_string(self):
        json_string = r'["	tab	character	in	string	"]'
        with self.assertRaisesRegex(JSONSyntaxError, "Unescaped control character in string"):
            parse(json_string)

    def test_exponential_notation(self):
        json_string = '[1.0e+10, 1e00, 2e+00, 2e-00]'
        self.assertEqual(parse(json_string), [1.0e+10, 1e00, 2e+00, 2e-00])

    def test_large_flat_array(self):
        large_json = '[' + ', '.join(str(i) for i in range(100000)) + ']'
        expected = list(range(100000))
        self.assertEqual(parse(large_json), expected)

    def test_large_flat_object(self):
        large_json = '{' + ', '.join(f'"key{i}": {i}' for i in range(100000)) + '}'
        expected = {f"key{i}": i for i in range(100000)}
        self.assertEqual(parse(large_json), expected)

    def test_control_character_in_string(self):
        json_string = '["This is a test\u0001string"]'
        with self.assertRaisesRegex(JSONSyntaxError, "Unescaped control character in string"):
            parse(json_string)

    # Test cases for Coding challenges test json
    def read_file(self, file):
        with open(file, "r") as f:
            return f.read()
        
    def test_json_parser_step1_invalid(self):
        file = "json_parser/tests/step1/invalid.json"
        json_string = self.read_file(file)
        with self.assertRaises(Exception) as context:
            parse(json_string)
        self.assertEqual(str(context.exception), "Invalid JSON: Input is empty or contains only whitespace.")

    def test_json_parser_step1_valid(self):
        file = "json_parser/tests/step1/valid.json"
        json_string = self.read_file(file)
        self.assertEqual(parse(json_string), {})

    def test_json_parser_step2_invalid(self):
        file = "json_parser/tests/step2/invalid.json"
        json_string = self.read_file(file)
        with self.assertRaisesRegex(JSONSyntaxError, "Unexpected trailing comma"):
            parse(json_string)

    def test_json_parser_step2_valid(self):
        file = "json_parser/tests/step2/valid.json"
        json_string = self.read_file(file)
        self.assertEqual(parse(json_string), {"key": "value"})
    
    def test_json_parser_step2_invalid2(self):
        file = "json_parser/tests/step2/invalid2.json"
        json_string = self.read_file(file)
        with self.assertRaisesRegex(JSONSyntaxError, "Expected a quoted key or a valid JSON value"):
            parse(json_string)

    def test_json_parser_step2_valid2(self):
        file = "json_parser/tests/step2/valid2.json"
        json_string = self.read_file(file)
        self.assertEqual(parse(json_string), {"key": "value", "key2": "value"})

    def test_json_parser_step3_invalid(self):
        file = "json_parser/tests/step3/invalid.json"
        json_string = self.read_file(file)
        with self.assertRaisesRegex(JSONSyntaxError, "Expected a quoted key or a valid JSON value"):
            parse(json_string)

    def test_json_parser_step3_valid(self):
        file = "json_parser/tests/step3/valid.json"
        json_string = self.read_file(file)
        self.assertEqual(parse(json_string), { 
                                            "key1": True,
                                            "key2": False,
                                            "key3": None,
                                            "key4": "value",
                                            "key5": 101
                                            })
        
    def test_json_parser_step4_invalid(self):
        file = "json_parser/tests/step4/invalid.json"
        json_string = self.read_file(file)
        with self.assertRaisesRegex(JSONSyntaxError, "Unexpected character"):
            parse(json_string)

    def test_json_parser_step4_valid(self):
        file = "json_parser/tests/step4/valid.json"
        json_string = self.read_file(file)
        self.assertEqual(parse(json_string), {
                                            "key": "value",
                                            "key-n": 101,
                                            "key-o": {},
                                            "key-l": []
                                            })

    def test_json_parser_step4_valid2(self):
        file = "json_parser/tests/step4/valid2.json"
        json_string = self.read_file(file)
        self.assertEqual(parse(json_string), {
                                            "key": "value",
                                            "key-n": 101,
                                            "key-o": {
                                                "inner key": "inner value"
                                            },
                                            "key-l": ["list value"]
                                            })

    #json.org test cases
    def test_json_parser_json_org_test_cases(self):
        TEST_DIR = Path("json_parser/tests/json.org_tests/test").resolve()
        print(f"Test directory: {TEST_DIR}")

        for filename in os.listdir(TEST_DIR):
            if filename.endswith(".json"):
                file_path = TEST_DIR / filename
                with open(file_path, 'r', encoding="utf-8") as file:
                    json_string = file.read()

                print(f"Testing {filename}...")
                    
                # The upstream depth fixture has exactly 20 levels, which this demo allows.
                if "fail" in filename and filename != "fail18.json":
                    with self.assertRaises(Exception):
                        parse(json_string)
                else:
                    expected = json.loads(json_string)
                    result = parse(json_string)
                    self.assertEqual(result, expected)


@pytest.mark.parametrize("open_container, close_container", [("[", "]"), ('{"x":', "}")])
def test_parser_allows_exactly_twenty_levels(open_container, close_container):
    empty = "[]" if open_container == "[" else "{}"
    permitted = open_container * (MAX_DEPTH - 1) + empty + close_container * (MAX_DEPTH - 1)

    parse(permitted)
    with pytest.raises(JSONDepthError):
        parse(open_container + permitted + close_container)


def test_parser_does_not_count_sibling_empty_containers_as_nesting():
    value = ([{}, []] * MAX_DEPTH) + [{"tail": [1]}]

    assert parse(json.dumps(value)) == value


@pytest.fixture
def parse_url():
    return reverse("parse_json")


def test_json_demo_limits_are_bounded_to_512_kib():
    assert MAX_PASTED_JSON_BYTES == 512 * 1024
    assert MAX_JSON_FILE_BYTES == 512 * 1024


@pytest.mark.parametrize("extra_bytes", [0, 1])
def test_parse_pasted_utf8_byte_boundary(client, parse_url, extra_bytes):
    raw_json = '["' + "é" * ((MAX_PASTED_JSON_BYTES - 4) // 2) + "x" * extra_bytes + '"]'
    assert len(raw_json.encode("utf-8")) == MAX_PASTED_JSON_BYTES + extra_bytes

    response = client.post(parse_url, {"json_input": raw_json})

    if extra_bytes:
        assert response.status_code == 400
        assert response.json() == {"status": "error", "message": "Pasted JSON is too large (max 512 KiB)."}
    else:
        assert response.status_code == 200
        assert response.json() == {"status": "success", "data": [raw_json[2:-2]]}


@pytest.mark.parametrize("extra_bytes", [0, 1])
def test_parse_json_file_size_boundary(client, parse_url, extra_bytes):
    content = b"[]" + b" " * (MAX_JSON_FILE_BYTES - 2 + extra_bytes)
    upload = SimpleUploadedFile("demo.JSON", content)

    response = client.post(parse_url, {"json_file": upload})

    if extra_bytes:
        assert response.status_code == 400
        assert response.json() == {"status": "error", "message": "JSON file is too large (max 512 KiB)."}
    else:
        assert response.status_code == 200
        assert response.json() == {"status": "success", "data": []}


def test_parse_rejects_former_1mib_paste_and_accepts_normal_json(client, parse_url):
    ok_response = client.post(parse_url, {"json_input": '{"ok": [1, true, null]}'})
    assert ok_response.status_code == 200
    assert ok_response.json() == {"status": "success", "data": {"ok": [1, True, None]}}

    over_paste = "[" + "0," * (512 * 1024 // 2) + "0]"
    assert len(over_paste.encode("utf-8")) > MAX_PASTED_JSON_BYTES
    paste_response = client.post(parse_url, {"json_input": over_paste})
    assert paste_response.status_code == 400
    assert paste_response.json() == {"status": "error", "message": "Pasted JSON is too large (max 512 KiB)."}

    over_upload = SimpleUploadedFile("dense.json", b"[" + b"0," * (512 * 1024 // 2) + b"0]")
    upload_response = client.post(parse_url, {"json_file": over_upload})
    assert upload_response.status_code == 400
    assert upload_response.json() == {"status": "error", "message": "JSON file is too large (max 512 KiB)."}


@pytest.mark.parametrize(
    "name, content, message",
    [
        ("demo.txt", b"[]", "Please upload a .json file."),
        ("demo.json", b"[\xff]", "JSON files must use UTF-8 encoding."),
        ("demo.json", b"", "Unable to parse the JSON input."),
    ],
)
def test_parse_rejects_unusable_file(client, parse_url, name, content, message):
    response = client.post(parse_url, {"json_file": SimpleUploadedFile(name, content)})

    assert response.status_code == 400
    assert response.json() == {"status": "error", "message": message}


@pytest.mark.parametrize(
    "raw_json, message",
    [
        ("", "Please paste JSON or upload a .json file."),
        ("\u00a0", "Unable to parse the JSON input."),
    ],
)
def test_parse_keeps_existing_empty_input_responses(client, parse_url, raw_json, message):
    response = client.post(parse_url, {"json_input": raw_json})

    assert response.status_code == 400
    assert response.json() == {"status": "error", "message": message}


def test_parse_returns_depth_error(client, parse_url):
    raw_json = "[" * (MAX_DEPTH + 1) + "]" * (MAX_DEPTH + 1)

    response = client.post(parse_url, {"json_input": raw_json})

    assert response.status_code == 400
    assert response.json() == {"status": "error", "message": "JSON nesting is too deep (max 20 levels)."}


@pytest.mark.parametrize(
    "raw_json, location, reason",
    [
        ("[\n privateKeyword\n]", "line 2, column 2", "Expected a quoted key or a valid JSON value"),
        ('{\n  "é": 1 "privateKey": 2\n}', "line 2, column 10", "Expected ',' or '}' after the object value"),
        ('{\r\n  "privateKey":\r\n', "line 3, column 1", "Unexpected end of input"),
        ("[1,\n]", "line 1, column 3", "Unexpected trailing comma"),
        (r'["privateText\q"]', "line 1, column 15", "Invalid string escape"),
        ('["privateText" §]', "line 1, column 16", "Unexpected character"),
    ],
)
def test_parse_returns_only_controlled_syntax_diagnostics(client, parse_url, raw_json, location, reason):
    response = client.post(parse_url, {"json_input": raw_json})

    assert response.status_code == 400
    assert response.json() == {"status": "error", "message": f"Invalid JSON at {location}. {reason}."}


@pytest.mark.parametrize(
    "raw_json, location, reason",
    [
        ("[²]", "line 1, column 2", "Unexpected character"),
        ("[1²]", "line 1, column 3", "Unexpected character"),
        ("[1e²]", "line 1, column 4", "Expected a digit in the exponent"),
        ("  \n  ", "line 2, column 3", "Unexpected end of input"),
    ],
)
def test_parse_reports_numeric_and_whitespace_errors_then_accepts_valid_json(client, parse_url, raw_json, location, reason):
    error = client.post(parse_url, {"json_input": raw_json})

    assert error.status_code == 400
    assert error.json() == {"status": "error", "message": f"Invalid JSON at {location}. {reason}."}

    success = client.post(parse_url, {"json_input": "[0, -3, 12.5, -4.2e+2]"})

    assert success.status_code == 200
    assert success.json() == {"status": "success", "data": [0, -3, 12.5, -420.0]}


def test_parse_reports_syntax_location_for_uploaded_json(client, parse_url):
    upload = SimpleUploadedFile("test.json", b"[1,\r 2 3]")
    response = client.post(parse_url, {"json_file": upload})

    assert response.status_code == 400
    assert response.json() == {
        "status": "error",
        "message": "Invalid JSON at line 2, column 4. Expected ',' or ']' after the array item.",
    }


def test_parse_sanitizes_nonfinite_result(client, parse_url):
    response = client.post(parse_url, {"json_input": "[1e999]"})

    assert response.status_code == 400
    assert response.json() == {"status": "error", "message": "Unable to parse the JSON input."}


def test_parse_sanitizes_unexpected_exceptions(client, parse_url, monkeypatch):
    def fail(_):
        raise RuntimeError("private diagnostic")

    monkeypatch.setattr("json_parser.views.parse", fail)

    response = client.post(parse_url, {"json_input": "{}"})

    assert response.status_code == 400
    assert response.json() == {"status": "error", "message": "Unable to parse the JSON input."}
