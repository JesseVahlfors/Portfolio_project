def bubble_sort(input_data, record_step):
    n = len(input_data)

    for i in range(n - 1):
        for j in range(n - i - 1):
            record_step({"type": "compare", "indices": [j, j + 1]})

            if input_data[j] > input_data[j + 1]:
                input_data[j], input_data[j + 1] = input_data[j + 1], input_data[j]

                record_step({"type": "swap", "indices": [j, j + 1]})

        record_step({"type": "sorted", "indices": [n - 1 - i]})

    # Mark the first element as sorted after the loop completes
    record_step({"type": "sorted", "indices": [0]})
    return input_data
