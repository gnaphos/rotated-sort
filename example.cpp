#include "rotated_array.hpp"

#include <array>
#include <iostream>

int main() {
    using rotated_sort::RotatedArray;

    RotatedArray<int> online(5);
    for (int key : {40, 10, 30, 10, 20}) {
        online.insert(key);
    }

    std::cout << "Third smallest: " << online.select(2) << '\n';
    std::cout << "Keys below 30: " << online.lower_bound_rank(30) << '\n';
    if (auto rank = online.find(30)) std::cout << "Found 30 at rank " << *rank << '\n';
    std::cout << "Online result:";
    for (int key : online.normalize()) std::cout << ' ' << key;
    std::cout << '\n';

    std::array batch{9, -3, 4, 4, 1};
    RotatedArray<int>::sort(batch);
    std::cout << "Batch result:";
    for (int key : batch) std::cout << ' ' << key;
    std::cout << '\n';
}
