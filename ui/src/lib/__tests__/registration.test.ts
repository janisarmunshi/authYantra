import { describe, expect, it } from 'vitest'
import { errorMessage, registrationPayload } from '../registration'

describe('registrationPayload', () => {
  it('leaves out a blank username, which the server would refuse', () => {
    expect(registrationPayload({ email: ' a@x.io ', password: 'Passw0rd!', username: '' })).toEqual({ email: 'a@x.io', password: 'Passw0rd!' })
    expect(registrationPayload({ email: 'a@x.io', password: 'p', username: '   ' })).not.toHaveProperty('username')
    expect(registrationPayload({ email: 'a@x.io', password: 'p' })).not.toHaveProperty('username')
  })
  it('keeps a typed username and carries the invitation', () => {
    expect(registrationPayload({ email: 'a@x.io', password: 'p', username: ' jane ' }, 'tok')).toEqual({ email: 'a@x.io', password: 'p', username: 'jane', invite_token: 'tok' })
  })
})

describe('errorMessage', () => {
  it('shows the server message, one string or a list', () => {
    expect(errorMessage('User already exists', 'x')).toBe('User already exists')
    expect(errorMessage([{ msg: 'String should have at least 3 characters', loc: ['body', 'username'] }], 'x')).toBe('username: String should have at least 3 characters')
    expect(errorMessage([{ msg: 'bad' }], 'x')).toBe('bad')
  })
  it('falls back when there is nothing to show', () => {
    expect(errorMessage(undefined, 'Registration failed.')).toBe('Registration failed.')
    expect(errorMessage([], 'Registration failed.')).toBe('Registration failed.')
  })
})
