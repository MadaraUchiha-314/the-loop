const LIMIT = 10;

class Shape {
  constructor(side) {
    this.side = side;
  }

  area() {
    return square(this.side);
  }

  #hidden() {
    return 0;
  }
}

function area(shape) {
  return shape.area();
}

function square(n) {
  return n * n;
}

const double = (n) => n * 2;

export { LIMIT, Shape, area };
export default function main() {
  return double(LIMIT);
}
