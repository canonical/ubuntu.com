import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter } from "react-router-dom";
import Routes from "./Routes";

jest.mock("../../api/queryFns", () => ({
  getUserPermissions: jest.fn().mockResolvedValue({
    is_credentials_admin: true,
  }),
}));
jest.mock("../UpcomingExams/UpcomingExams", () => () => (
  <div>upcoming exams</div>
));
jest.mock("../ExamResults/ExamResults", () => () => <div>exam results</div>);
jest.mock("../KeysList/KeysList", () => () => <div>keys list</div>);
jest.mock("../TestTakers/TestTakers", () => () => <div>test takers</div>);
jest.mock("../CertificationsIssued/CertificationIssued", () => () => (
  <div>certifications issued</div>
));
jest.mock("../BadgeTracking/BadgeTracking", () => () => (
  <div>badge tracking</div>
));
jest.mock("../UserBans/UserBans", () => () => <div>user bans</div>);
jest.mock("../UserBanForm/UserBanForm", () => () => <div>user ban form</div>);

const renderAt = (path: string) => {
  window.history.pushState({}, "", path);
  return render(
    <BrowserRouter basename="/credentials/dashboard">
      <QueryClientProvider client={new QueryClient()}>
        <Routes />
      </QueryClientProvider>
    </BrowserRouter>,
  );
};

describe("Routes", () => {
  it("redirects the index route to the upcoming exams tab", async () => {
    renderAt("/credentials/dashboard/");

    expect(await screen.findByText("upcoming exams")).toBeInTheDocument();
    expect(window.location.pathname).toBe(
      "/credentials/dashboard/exams/upcoming",
    );
  });

  it("switches tabs within the nested exams routes", async () => {
    renderAt("/credentials/dashboard/exams/upcoming");

    expect(await screen.findByText("upcoming exams")).toBeInTheDocument();
    await userEvent.click(await screen.findByText("Exam Results"));

    expect(await screen.findByText("exam results")).toBeInTheDocument();
    expect(screen.queryByText("upcoming exams")).not.toBeInTheDocument();
    expect(window.location.pathname).toBe(
      "/credentials/dashboard/exams/results",
    );
  });

  it("renders sibling top-level routes", async () => {
    renderAt("/credentials/dashboard/credly/badge-tracking");

    expect(await screen.findByText("badge tracking")).toBeInTheDocument();
  });
});
