import { Suspense, lazy } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { useAuth } from '@/context/AuthContext'
import { AppLayout } from '@/components/layout/AppLayout'
import { LoginPage } from '@/pages/auth/LoginPage'
import { AcceptInvitePage } from '@/pages/auth/AcceptInvitePage'
import { loginFor } from '@/lib/nextPath'
import { ConsoleGate } from '@/components/ConsoleGate'
import { OAuthConsentPage } from '@/pages/oauth/OAuthConsentPage'
import { Loader2 } from 'lucide-react'

// the admin screens load when opened; signing in only needs the sign-in and consent pages
const ForgotPasswordPage = lazy(() => import('@/pages/auth/ForgotPasswordPage').then((m) => ({ default: m.ForgotPasswordPage })))
const KeepAccountPage = lazy(() => import('@/pages/auth/KeepAccountPage').then((m) => ({ default: m.KeepAccountPage })))
const ResetPasswordPage = lazy(() => import('@/pages/auth/ResetPasswordPage').then((m) => ({ default: m.ResetPasswordPage })))
const GoogleCallbackPage = lazy(() => import('@/pages/auth/GoogleCallbackPage').then((m) => ({ default: m.GoogleCallbackPage })))
const DashboardPage = lazy(() => import('@/pages/DashboardPage').then((m) => ({ default: m.DashboardPage })))
const OrganizationsPage = lazy(() => import('@/pages/organizations/OrganizationsPage').then((m) => ({ default: m.OrganizationsPage })))
const OrganizationDetailPage = lazy(() => import('@/pages/organizations/OrganizationDetailPage').then((m) => ({ default: m.OrganizationDetailPage })))
const UsersPage = lazy(() => import('@/pages/users/UsersPage').then((m) => ({ default: m.UsersPage })))
const RolesPage = lazy(() => import('@/pages/roles/RolesPage').then((m) => ({ default: m.RolesPage })))
const EndpointsPage = lazy(() => import('@/pages/endpoints/EndpointsPage').then((m) => ({ default: m.EndpointsPage })))
const AppsPage = lazy(() => import('@/pages/apps/AppsPage').then((m) => ({ default: m.AppsPage })))
const ProfilePage = lazy(() => import('@/pages/ProfilePage').then((m) => ({ default: m.ProfilePage })))
const AuditLogsPage = lazy(() => import('@/pages/audit/AuditLogsPage').then((m) => ({ default: m.AuditLogsPage })))
const PlatformOrganizationsPage = lazy(() => import('@/pages/platform/PlatformOrganizationsPage').then((m) => ({ default: m.PlatformOrganizationsPage })))
const PlatformOrganizationDetailPage = lazy(() => import('@/pages/platform/PlatformOrganizationDetailPage').then((m) => ({ default: m.PlatformOrganizationDetailPage })))
const PlatformUsersPage = lazy(() => import('@/pages/platform/PlatformUsersPage').then((m) => ({ default: m.PlatformUsersPage })))
const PlatformAnnouncementsPage = lazy(() => import('@/pages/platform/PlatformAnnouncementsPage').then((m) => ({ default: m.PlatformAnnouncementsPage })))
const PlatformUserDetailPage = lazy(() => import('@/pages/platform/PlatformUserDetailPage').then((m) => ({ default: m.PlatformUserDetailPage })))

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
  return isAuthenticated ? <ConsoleGate>{children}</ConsoleGate> : <Navigate to={loginFor(`${location.pathname}${location.search}`)} replace />
}

/** Invitation emails for new people link to /register?invite=…; the sign-in page carries it. */
function RegisterRedirect() {
  const { search } = useLocation()
  return <Navigate to={`/login${search}`} replace />
}

function App() {
  return (
    <Suspense fallback={<div className="min-h-screen flex items-center justify-center"><Loader2 className="h-6 w-6 animate-spin text-slate-400" /></div>}>
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/register" element={<RegisterRedirect />} />
      {/* Invitation emails link here; the page signs the person in first when needed */}
      <Route path="/accept-invite" element={<AcceptInvitePage />} />
      <Route path="/forgot-password" element={<ForgotPasswordPage />} />
      <Route path="/reset-password" element={<ResetPasswordPage />} />
      {/* "Keep my account" link from the account-closed email */}
      <Route path="/account/keep" element={<KeepAccountPage />} />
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
        <Route path="platform/organizations" element={<PlatformOrganizationsPage />} />
        <Route path="platform/organizations/:orgId" element={<PlatformOrganizationDetailPage />} />
        <Route path="platform/users" element={<PlatformUsersPage />} />
        <Route path="platform/users/:userId" element={<PlatformUserDetailPage />} />
        <Route path="platform/announcements" element={<PlatformAnnouncementsPage />} />
        {/* Organization detail now uses search params for tabs */}
      </Route>

      {/* Catch-all */}
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
    </Suspense>
  )
}

export default App
