def selection_sort(input_data, record_step):
    n = len(input_data)

    for i in range(n - 1):
        minIdx = i

        for j in range(i + 1, n):
            record_step({"type": "compare", "indices": [j, minIdx]})
            if input_data[j] < input_data[minIdx]:
                minIdx = j

        if minIdx != i:
            input_data[i], input_data[minIdx] = input_data[minIdx], input_data[i]
            record_step({"type": "swap", "indices": [i, minIdx]})

        record_step({"type": "sorted", "indices": [i]})
    record_step({"type": "sorted", "indices": [n - 1]})

    return input_data
