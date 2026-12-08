import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider, useAuth } from "./auth";
import { Layout } from "./Layout";
import { LoginPage } from "./LoginPage";
import { RoleGuard } from "../shared/RoleGuard";
import { LoadingState } from "../shared/StateViews";
import { OperationsPage } from "../features/operations/OperationsPage";
import { AnomaliesPage } from "../features/anomalies/AnomaliesPage";
import { ForecastPage } from "../features/forecast/ForecastPage";
import { KnowledgePage } from "../features/knowledge/KnowledgePage";
import { PlatformPage } from "../features/platform/PlatformPage";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      staleTime: 10_000,
    },
  },
});

function DefaultLandingRedirect() {
  const { user } = useAuth();
  if (user?.role === "engineer") return <Navigate to="/knowledge" replace />;
  if (user?.role === "planner") return <Navigate to="/forecast" replace />;
  return (
    <RoleGuard allowedRoles={["operator", "admin"]}>
      <OperationsPage />
    </RoleGuard>
  );
}

function AuthenticatedApp() {
  const { user, loading } = useAuth();

  if (loading) {
    return (
      <div className="min-h-screen bg-slate-950 flex items-center justify-center p-6">
        <LoadingState label="Verifying operator session..." />
      </div>
    );
  }

  if (!user) {
    return <LoginPage />;
  }

  return (
    <Layout>
      <Routes>
        <Route path="/" element={<DefaultLandingRedirect />} />
        <Route
          path="/anomalies"
          element={
            <RoleGuard allowedRoles={["operator", "admin"]}>
              <AnomaliesPage />
            </RoleGuard>
          }
        />
        <Route
          path="/forecast"
          element={
            <RoleGuard allowedRoles={["operator", "planner", "admin"]}>
              <ForecastPage />
            </RoleGuard>
          }
        />
        <Route
          path="/knowledge"
          element={
            <RoleGuard allowedRoles={["operator", "engineer", "planner", "admin"]}>
              <KnowledgePage />
            </RoleGuard>
          }
        />
        <Route
          path="/platform"
          element={
            <RoleGuard allowedRoles={["admin"]}>
              <PlatformPage />
            </RoleGuard>
          }
        />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </Layout>
  );
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <BrowserRouter>
          <AuthenticatedApp />
        </BrowserRouter>
      </AuthProvider>
    </QueryClientProvider>
  );
}
