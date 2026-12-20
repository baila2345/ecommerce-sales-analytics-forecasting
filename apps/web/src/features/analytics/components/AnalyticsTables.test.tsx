import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { ProductTable } from "./AnalyticsTables";

describe("product table controls", () => {
  it("sorts revenue and filters the visible rows", async () => {
    const user = userEvent.setup();
    render(<ProductTable rows={[
      { product_id: "item-a-123456", category: "Sách", revenue: 100, units: 1, orders: 1 },
      { product_id: "item-b-123456", category: "Đồ chơi", revenue: 300, units: 3, orders: 2 },
    ]} />);
    await user.click(screen.getByRole("button", { name: "Sắp xếp theo Doanh thu" }));
    const rows = screen.getAllByRole("row").slice(1);
    expect(within(rows[0]).getByText("Đồ chơi")).toBeInTheDocument();
    await user.type(screen.getByRole("searchbox", { name: "Tìm sản phẩm" }), "Sách");
    expect(screen.getAllByRole("row")).toHaveLength(2);
    expect(screen.getByText("Sách")).toBeInTheDocument();
  });
});
