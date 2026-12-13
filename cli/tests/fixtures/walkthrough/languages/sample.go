package fixture

const Limit = 10

const hiddenFactor = 2

type Pair = [2]int

type Named interface {
	Name() string
}

type Shape struct {
	side int
}

type colour int

func (s *Shape) Area() int {
	return square(s.side)
}

func (s Shape) hidden() int {
	return 0
}

func Area(s *Shape) int {
	return s.Area() * hiddenFactor
}

func square(n int) int {
	return n * n
}
