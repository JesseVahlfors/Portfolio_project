from typing import Dict, Union, List, NoReturn
from .scanner import JSON_WHITESPACE, Scanner, Token, TokenType

JSONValue = Union[str, int, float, bool, None, 'JSONObject', 'JSONArray']
JSONObject = Dict[str, JSONValue]
JSONArray = List[JSONValue]


def parse(json_string: str) -> JSONValue:
    if not isinstance(json_string, str):
        raise Exception("Invalid JSON: Input must be a valid JSON string")
    # Let nonempty JSON whitespace reach the scanner's EOF token.
    if not json_string or (json_string.isspace() and json_string.strip(JSON_WHITESPACE)):
        raise Exception("Invalid JSON: Input is empty or contains only whitespace.")
    
    scanner = Scanner(json_string)
    tokens = scanner.scan_tokens()


    def parse_object(scanner: Scanner) -> JSONObject:
        scanner.increase_depth()
        obj = {}
        consume(scanner, TokenType.LBRACE)
        while scanner.tokens[scanner.current_position].token_type != TokenType.RBRACE:
            key = consume(scanner, TokenType.STRING, "Expected a quoted object key").value
            consume(scanner, TokenType.COLON, "Expected ':' after the object key")
            value = parse_value(scanner)
            obj[key] = value

            next_token = scanner.tokens[scanner.current_position].token_type

            if next_token == TokenType.COMMA:
                consume(scanner, TokenType.COMMA)
                if scanner.tokens[scanner.current_position].token_type == TokenType.RBRACE:
                    error(tokens[scanner.current_position - 1], "Unexpected trailing comma")
            elif next_token == TokenType.RBRACE:
                break
            else:
                error(tokens[scanner.current_position], "Expected ',' or '}' after the object value")
           
        consume(scanner, TokenType.RBRACE)
        scanner.decrease_depth()
        return obj
    
    def parse_array(scanner: Scanner) -> JSONArray:
        scanner.increase_depth()
        arr = []
        consume(scanner, TokenType.LBRACKET)
        while scanner.tokens[scanner.current_position].token_type != TokenType.RBRACKET:
            value = parse_value(scanner)
            arr.append(value)
            if scanner.tokens[scanner.current_position].token_type == TokenType.COMMA:
                consume(scanner, TokenType.COMMA)
                if scanner.tokens[scanner.current_position].token_type == TokenType.RBRACKET:
                    error(tokens[scanner.current_position - 1], "Unexpected trailing comma")
            elif scanner.tokens[scanner.current_position].token_type != TokenType.RBRACKET:
                error(tokens[scanner.current_position], "Expected ',' or ']' after the array item")
        consume(scanner, TokenType.RBRACKET)
        scanner.decrease_depth()
        return arr

    def consume(scanner: Scanner, token_type: TokenType, message: str = "Unexpected token") -> Token:
        token = tokens[scanner.current_position]
        if token.token_type != token_type:
            error(token, message)
        scanner.current_position += 1
        return token

    def error(token: Token, message: str) -> NoReturn:
        if token.token_type == TokenType.EOF:
            message = "Unexpected end of input"
        raise scanner.syntax_error(message, token.offset)
    

    def parse_value(scanner: Scanner) -> JSONValue:
        token = scanner.tokens[scanner.current_position]
        match token.token_type:
            case TokenType.LBRACE:
                return parse_object(scanner)
            case TokenType.LBRACKET:
                return parse_array(scanner)
            case TokenType.STRING:
                return consume(scanner, TokenType.STRING).value
            case TokenType.NUMBER:
                num = consume(scanner, TokenType.NUMBER).value
                if "." not in num and "e" not in num and "E" not in num:
                    return int(num)
                
                else:
                    return float(num)
            case TokenType.BOOLEAN:
                return consume(scanner, TokenType.BOOLEAN).value
            case TokenType.NULL:
                return consume(scanner, TokenType.NULL).value
            case _:
                error(token, "Expected a JSON value")
            
    result = parse_value(scanner)

    if scanner.current_position < len(tokens) - 1:
        error(tokens[scanner.current_position], "Unexpected content after the closing bracket or brace")
            
    return result



