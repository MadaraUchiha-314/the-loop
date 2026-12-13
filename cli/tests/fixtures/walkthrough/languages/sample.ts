export const LIMIT = 10;
const hiddenFactor = 2;

export type Pair = [number, number];

export interface Named {
  name: string;
}

export enum Colour {
  Red = "red",
  Blue = "blue",
}

export class Shape implements Named {
  name = "shape";
  constructor(private side: number) {}

  area(): number {
    return square(this.side);
  }

  private hidden(): number {
    return 0;
  }
}

export function area(shape: Shape): number {
  return shape.area() * hiddenFactor;
}

function square(n: number): number {
  return n * n;
}

export const double = (n: number): number => n * 2;
