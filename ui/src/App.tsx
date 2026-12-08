import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { useAuth } from '@/context/AuthContext'
import { AppLayout } from '@/components/layout/AppLayout'
import { LoginPage } from '@/pages/auth/LoginPage'
import { ForgotPasswordPage } from '@/pages/auth/ForgotPasswordPage'
import { ResetPasswordPage } from '@/pages/auth/ResetPasswordPage'
import { GoogleCallbackPage } from '@/pages/auth/GoogleCallbackPage'
import { AcceptInvitePage } from '@/pages/auth/AcceptInvitePage'
import { loginFor } from '@/lib/nextPath'
import { DashboardPage } from '@/pages/DashboardPage'
import { OrganizationsPage } from '@/pages/organizations/OrganizationsPage'
import { OrganizationDetailPage } from '@/pages/organizations/OrganizationDetailPage'
import { UsersPage } from '@/pages/users/UsersPage'
import { RolesPage } from '@/pages/roles/RolesPage'
import { EndpointsPage } from '@/pages/endpoints/EndpointsPage'
import { AppsPage } from '@/pages/apps/AppsPage'
import { ProfilePage } from '@/pages/ProfilePage'
import { AuditLogsPage } from '@/pages/audit/AuditLogsPage'
import { OAuthConsentPage } from '@/pages/oauth/OAuthConsentPage'
import { Loader2 } from 'lucide-react'

function RequireAuth({ children }: { children: React.ReactNode }) {
  const { isAuthenticated, isLoading } = useAuth()
  const location = useLocation()

  if (isLoading) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <Loader2 className="h-8 w-8 animate-spin text-indigo-500" />
      </div>
    )
  }

  // signed out: sign in, then come back to the page that was asked for
  return isAuthenticated ? <>{children}</> : <Navigate to={loginFor(`${location.pathname}${location.search}`)} replace />
}

/** Invitation emails for new people link to /register?invite=…; the sign-in page carries it. */
function RegisterRedirect() {
  const { search } = useLocation()
  return <Navigate to={`/login${search}`} replace />
}

function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/register" element={<RegisterRedirect />} />
      {/* Invitation emails link here; the page signs the person in first when needed */}
      <Route path="/accept-invite" element={<AcceptInvitePage />} />
      <Route path="/forgot-password" element={<ForgotPasswordPage />} />
      <Route path="/reset-password" element={<ResetPasswordPage />} />
      {/* Public OAuth consent page — no auth wrapper, handles its own login */}
      <Route path="/oauth/consent" element={<OAuthConsentPage />} />
      {/* Google OAuth redirect target — exchanges code for tokens */}
      <Route path="/oauth/google/callback" element={<GoogleCallbackPage />} />

      <Route
        path="/"
        element={
          <RequireAuth>
            <AppLayout />
          </RequireAuth>
        }
      >
        <Route index element={<DashboardPage />} />
        <Route path="organizations" element={<OrganizationsPage />} />
        <Route path="organizations/:orgId" element={<OrganizationDetailPage />} />
        <Route path="users" element={<UsersPage />} />
        <Route path="roles" element={<RolesPage />} />
        <Route path="endpoints" element={<EndpointsPage />} />
        <Route path="apps" element={<AppsPage />} />
        <Route path="audit" element={<AuditLogsPage />} />
        <Route path="profile" element={<ProfilePage />} />
        {/* Organization detail now uses search params for tabs */}
      </Route>

      {/* Catch-all */}
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}

export default App
