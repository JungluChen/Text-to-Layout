module notch_probe #(
    parameter F0_MHZ = 6000,
    parameter Q_FACTOR = 10000,
    parameter WIDTH = 8,
    parameter DEPTH_PERMILLE = 990
) (
    input wire clk,
    input wire rst_n,
    input wire [WIDTH-1:0] data_in,
    output reg [WIDTH-1:0] data_out,
    output wire valid
);
    localparam MAX_COUNT = 255;
    reg [WIDTH-1:0] counter;
    assign valid = (counter == MAX_COUNT);
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)
            counter <= 0;
        else
            counter <= counter + 1;
    end
    always @(posedge clk) begin
        data_out <= data_in + counter;
    end
endmodule
