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

# Get the present value of a future projected value
def pv_of_fv(future_value, discount_rate, year):
    return future_value/((1+discount_rate)**year)
    
terminal_value = 583536
discount_rate = 0.095
year = 10

print(pv_of_fv(terminal_value, discount_rate, year))
# test calculating the PV terminal value
# def pv_terminal_value_of_fv(terminal_value, discount_rate, year):
#     return pv_of_fv(terminal_value, dis)