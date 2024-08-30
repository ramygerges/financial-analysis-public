def calculate_growth_percentage(old_value, new_value):
    if old_value == 0:
        return 0
    growth_percentage = ((new_value - old_value) / old_value) * 100
    return growth_percentage

def formatted_growth_percentage(old_value, new_value):
    return f"{calculate_growth_percentage(old_value, new_value):.2f}%"

def sum_all_values(values):
    sum = 0
    for (i, value) in values:
        sum += value

    print(sum)
    return sum
    

numbers = [
    20000,
    21800,
    23762,
    25901,
    28232,
    30772,
    33542,
    36561,
    39851
]

for count, number in enumerate(numbers, start=1):
    print(number)
# print(sum(numbers))
# print(formatted_growth_percentage(50, 100))