def insertion_sort(input_data, record_step):
    n = len(input_data)

    for i in range(1, n):
        key = input_data[i]
        j = i - 1

        record_step(
            {
                "type": "hold",
                "value": key,
            }
        )
        record_step({"type": "gap", "index": i})

        while j >= 0:
            record_step(
                {
                    "type": "compare",
                    "indices": [j],
                }
            )
            if input_data[j] <= key:
                break
            input_data[j + 1] = input_data[j]
            record_step(
                {
                    "type": "write",
                    "index": j + 1,
                    "value": input_data[j],
                }
            )
            record_step({"type": "gap", "index": j})
            j -= 1
        input_data[j + 1] = key
        record_step({"type": "write", "index": j + 1, "value": key})
        record_step(
            {
                "type": "release",
            }
        )
        record_step({"type": "ungap"})
    record_step({"type": "sorted", "indices": list(range(n))})
    return input_data
