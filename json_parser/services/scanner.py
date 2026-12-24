from enum import StrEnum, auto
from typing import Any, List

MAX_DEPTH = 20
JSON_WHITESPACE = " \t\r\n"


def is_ascii_digit(char: str) -> bool:
    return "0" <= char <= "9"


class JSONDepthError(ValueError):
    """The input exceeds the JSON container nesting limit."""


class JSONSyntaxError(ValueError):
    """An expected syntax failure with a controlled reason and source location."""

    def __init__(self, reason: str, line: int, column: int):
        super().__init__(reason)
        self.reason = reason
        self.line = line
        self.column = column


class TokenType(StrEnum): 
    STRING = auto()
    NUMBER = auto()
    BOOLEAN = auto()
    NULL = auto()
    LBRACE = auto()
    RBRACE = auto()
    LBRACKET = auto()
    RBRACKET = auto()
    COMMA = auto()
    COLON = auto()
    EOF = auto()

class Token:
    def __init__(self, token_type: TokenType, value: Any, offset: int = 0):
        self.token_type = token_type
        self.value = value
        self.offset = offset
    
    def __str__(self):
        return f"{self.token_type}: {self.value}"
    
    def __repr__(self):
        return self.__str__()

class Scanner:
    def __init__(self, json_string: str):
        self.json_string = json_string
        self.start = 0
        self.current_position = 0
        self.tokens: List[Token] = []
        self.line = 1
        self.current_depth = 0
       

    def increase_depth(self):
        self.current_depth += 1
        if self.current_depth > MAX_DEPTH:
            raise JSONDepthError(f"Invalid JSON: Maximum depth exceeded. Maximum depth is {MAX_DEPTH}. Current depth is at {self.current_depth} at line {self.line} and index {self.current_position}, token type: {self.tokens[self.current_position].token_type}")

    def decrease_depth(self):
        self.current_depth -= 1
        if self.current_depth < 0:
            raise Exception("Invalid JSON: Depth cannot be negative.")
        
    def scan_tokens(self) -> list[Token]:
        # Require a container at the start unless the input is all JSON whitespace.
        if not self.is_at_end(): 
            first_char = self.json_string[0]
            if first_char not in '{[' and self.json_string.strip(JSON_WHITESPACE):
                raise self.syntax_error("JSON must start with an object or array", 0)
            
        while not self.is_at_end():
            self.start = self.current_position
            self.scan_token()
        self.tokens.append(Token(TokenType.EOF, None, self.current_position))
        self.current_position = 0
        return self.tokens

    def is_at_end(self) -> bool:
        return self.current_position >= len(self.json_string)

    def syntax_error(self, reason: str, offset: int) -> JSONSyntaxError:
        # Count source characters, treating CRLF and lone CR as line breaks.
        prefix = self.json_string[:offset].replace('\r\n', '\n').replace('\r', '\n')
        return JSONSyntaxError(reason, prefix.count('\n') + 1, len(prefix) - prefix.rfind('\n'))

    def add_token(self, token_type: TokenType, value: Any):
        self.tokens.append(Token(token_type, value, self.start))
    
    def scan_token(self):
        char = self.advance()
        match char:
            case '{':
                self.add_token(TokenType.LBRACE, char)
            case '}':
                self.add_token(TokenType.RBRACE, char)
            case '[':
                self.add_token(TokenType.LBRACKET, char)
            case ']':
                self.add_token(TokenType.RBRACKET, char)
            case ':':
                self.add_token(TokenType.COLON, char)
            case ' ' | '\r' | '\t':
                pass
            case '\n':
                self.line += 1
            case '"':
                self.add_string()
            case ',':
                self.add_token(TokenType.COMMA, char)
            case _:
                if is_ascii_digit(char) or char == '-':
                    self.add_number()
                elif char.isalpha():
                    self.add_keyword()
                else:
                    raise self.syntax_error("Unexpected character", self.start)

             
    def advance(self) -> str:
        char = self.json_string[self.current_position]
        self.current_position += 1
        return char
    
    def add_string(self):
        value = []
        while not self.is_at_end() and self.peek() != '"':
            if self.peek() == '\\':
                self.advance()
                if self.is_at_end():
                    raise self.syntax_error("Unterminated string", self.current_position)
                escape_char = self.advance()
                if escape_char not in ('"', '\\', '/', 'b', 'f', 'n', 'r', 't', 'u'):
                    raise self.syntax_error("Invalid string escape", self.current_position - 1)
                if escape_char == 'u':
                    escape_start = self.current_position
                    hex_digits = ""
                    for _ in range(4):
                        if self.is_at_end() or not self.peek().isalnum():
                            raise self.syntax_error("Invalid Unicode escape", self.current_position)
                        hex_digits += self.advance()
                    try:
                        value.append(chr(int(hex_digits, 16)))
                    except ValueError:
                        raise self.syntax_error("Invalid Unicode escape", escape_start) from None
                else:
                    escape_map = {
                        '"': '"',
                        '\\': '\\',
                        '/': '/',
                        'b': '\b',
                        'f': '\f',
                        'n': '\n',
                        'r': '\r',
                        't': '\t'
                    }
                    value.append(escape_map[escape_char])
            else:
                char = self.advance()

                if ord(char) < 0x20:
                    raise self.syntax_error("Unescaped control character in string", self.current_position - 1)
                
                value.append(char)


        if self.is_at_end():
            raise self.syntax_error("Unterminated string", self.current_position)
            
        self.advance() # consume closing quote
        self.add_token(TokenType.STRING, ''.join(value))
     
    def add_number(self):
        value = []
        value.append(self.json_string[self.current_position - 1]) # starting with the first digit

        # negative sign
        if value[0] == '-':
            if not is_ascii_digit(self.peek()):
                raise self.syntax_error("Expected a digit after the minus sign", self.current_position)
            value.append(self.advance())

        # leading zero check
        if value[-1] == '0':
            if is_ascii_digit(self.peek()):
                raise self.syntax_error("Leading zeros in number", self.current_position)

        # integer part
        while is_ascii_digit(self.peek()):
            value.append(self.advance())
        
        # decimal part
        if not self.is_at_end() and self.peek() == '.':
            value.append(self.advance())
            if not is_ascii_digit(self.peek()):
                raise self.syntax_error("Expected a digit after the decimal point", self.current_position)
            while is_ascii_digit(self.peek()):
                value.append(self.advance())

        # exponent part
        if not self.is_at_end() and self.peek() in ('e', 'E'):
            value.append(self.advance())
            if not self.is_at_end() and self.peek() in ('+', '-'):
                value.append(self.advance())
            if not is_ascii_digit(self.peek()):
                raise self.syntax_error("Expected a digit in the exponent", self.current_position)
            while is_ascii_digit(self.peek()):
                value.append(self.advance())

        self.add_token(TokenType.NUMBER, ''.join(value))
       
    
    def add_keyword(self):
        # Get the keyword
        while not self.is_at_end() and self.peek().isalnum():
            self.advance()
        value = self.json_string[self.start:self.current_position]

        # Check if it is valid
        keywords = {"true": True, "false": False, "null": None}    
        if value in keywords:
            token_type = TokenType.BOOLEAN if value in ("true", "false") else TokenType.NULL
            self.add_token(token_type, keywords[value])
        else:
            raise self.syntax_error("Expected a quoted key or a valid JSON value", self.start)
        

    def peek(self) -> str:
        if self.is_at_end():
            return "\0" # return null character
        return self.json_string[self.current_position]
