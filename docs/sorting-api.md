# Sorting API contract

Send a `POST` to `/api/sorting/sort/` with `Content-Type: application/json`
and a UTF-8 JSON object. The endpoint is stateless and accepts anonymous requests
without a CSRF token. Send cross-origin requests without credentials.

```json
{"array":[3,1,2],"algorithm":"bubble"}
```

- Generate 1–34 array items, each an integer from 1 through 10, inclusive.
  Repeated values are valid. Booleans, strings, and fractional or exponent
  number tokens are invalid as array items.
- Choose one case-sensitive algorithm ID from `bubble`, `selection`, `insertion`,
  `merge`, and `quick`. Additional object fields are ignored.
- The entire request body, including whitespace, must be at most 1,024 bytes.

## Successful response

HTTP 200 returns a compact JSON object with `sorted` (the ascending array),
`steps` (the complete replay in order), and `stats` (four integer counters).
Start replay from a copy of the input. All positions are zero-based. Only
`swap`, `write`, and `move` change the displayed array.

| Step `type` | Other fields | Replay behavior |
| --- | --- | --- |
| `compare` | `indices` | Highlight the positions compared. Insertion sort supplies one index when comparing with its held key. |
| `swap` | `indices` | Exchange the values at two distinct positions. |
| `write` | `index`, `value` | Replace one position's value. |
| `hold` | `value` | Display a held value separately from the array. |
| `release` | none | Clear the held value. |
| `gap` | `index` | Replace the current visual gap position. |
| `ungap` | none | Clear the gap. |
| `move` | `from`, `to` | Remove the value at `from` and insert it at the distinct `to` position, shifting intervening values. |
| `group` | `start`, `length`, `depth` | Set the visualization depth of a contiguous range. Ranges have at least two positions. A later step can set a shallower depth. |
| `pivot` | `index` | Replace the highlighted pivot position. A swap that moves the pivot is followed by a pivot step with its new position. |
| `unpivot` | none | Clear the pivot highlight. |
| `sorted` | `indices` | Permanently mark one or more positions as finalized. |

Each step affects only the state specified in the table. The `comparisons`,
`writes`, `swaps`, and `moves` counters count `compare`, `write`, `swap`, and
`move` steps respectively. A swap or move adds one to its own counter.
Visualization steps add nothing to the counters.

The replay may contain at most 2,048 steps. The uncompressed, compact JSON
response may occupy at most 131,072 bytes. Every supported input gets a complete
replay. A result over either budget is an internal error and returns no replay.

## Errors

The endpoint returns a JSON object with an `error` message and a machine-readable
`code`. Clients can branch on these codes.

| HTTP status | Code | Meaning |
| --- | --- | --- |
| 400 | `invalid_json` | The body is malformed JSON or invalid UTF-8. |
| 400 | `invalid_object` | The top-level JSON value is a non-object. |
| 400 | `invalid_array` | The array is missing or violates its type, size, or item constraints. |
| 400 | `invalid_algorithm` | The algorithm is missing or is outside the supported IDs. |
| 405 | `method_not_allowed` | Use POST. The response includes `Allow: POST`. |
| 413 | `request_too_large` | The body exceeds 1,024 bytes. |
| 415 | `unsupported_media_type` | The request requires `application/json`. |
| 500 | `trace_too_large`, `response_too_large` | The server exceeded one of its result budgets. |

## Browser access and release

Configure `SORTING_CORS_ALLOWED_ORIGINS` with a comma-separated list of exact
React frontend origins, including scheme and any port. The list defaults to
empty. For local Vite development, set it to `http://localhost:5173` if that
matches the frontend. The sorting route allows a cross-origin POST with a
`Content-Type` header and omits the credentials permission. Portfolio's
`CORS_ALLOWED_ORIGINS` continues to apply to its existing routes.

Decide and record the request-rate policy before public release. The per-request
limits here bound the work and response of an individual call.
