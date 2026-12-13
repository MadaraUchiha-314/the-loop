package fixture;

public class Sample {
    public static final int LIMIT = 10;
    private static final int HIDDEN_FACTOR = 2;

    public enum Colour {
        RED,
        BLUE;

        public String label() {
            return name().toLowerCase();
        }
    }

    public interface Named {
        String name();
    }

    private final int side;

    public Sample(int side) {
        this.side = side;
    }

    public int area() {
        return square(side) * HIDDEN_FACTOR;
    }

    private static int square(int n) {
        return n * n;
    }
}
