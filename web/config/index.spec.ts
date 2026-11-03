import { resetReg, resolveLoopbackAwareApiPrefix, validPassword, VAR_REGEX } from './index'

describe('config test', () => {
  const passwordRegex = validPassword

  // Valid passwords
  it('Valid passwords: contains letter+digit, length ≥8', () => {
    expect(passwordRegex.test('password1')).toBe(true)
    expect(passwordRegex.test('PASSWORD1')).toBe(true)
    expect(passwordRegex.test('12345678a')).toBe(true)
    expect(passwordRegex.test('a1b2c3d4')).toBe(true)
    expect(passwordRegex.test('VeryLongPassword123')).toBe(true)
    expect(passwordRegex.test('short1')).toBe(false)
  })

  // Missing letter
  it('Invalid passwords: missing letter', () => {
    expect(passwordRegex.test('12345678')).toBe(false)
    expect(passwordRegex.test('!@#$%^&*123')).toBe(false)
  })

  // Missing digit
  it('Invalid passwords: missing digit', () => {
    expect(passwordRegex.test('password')).toBe(false)
    expect(passwordRegex.test('PASSWORD')).toBe(false)
    expect(passwordRegex.test('AbCdEfGh')).toBe(false)
  })

  // Too short
  it('Invalid passwords: less than 8 characters', () => {
    expect(passwordRegex.test('pass1')).toBe(false)
    expect(passwordRegex.test('abc123')).toBe(false)
    expect(passwordRegex.test('1a')).toBe(false)
  })

  // Boundary test
  it('Boundary test: exactly 8 characters', () => {
    expect(passwordRegex.test('abc12345')).toBe(true)
    expect(passwordRegex.test('1abcdefg')).toBe(true)
  })

  // Special characters
  it('Special characters: non-whitespace special chars allowed', () => {
    expect(passwordRegex.test('pass@123')).toBe(true)
    expect(passwordRegex.test('p@$$w0rd')).toBe(true)
    expect(passwordRegex.test('!1aBcDeF')).toBe(true)
  })

  // Contains whitespace
  it('Invalid passwords: contains whitespace', () => {
    expect(passwordRegex.test('pass word1')).toBe(false)
    expect(passwordRegex.test('password1 ')).toBe(false)
    expect(passwordRegex.test(' password1')).toBe(false)
    expect(passwordRegex.test('pass\tword1')).toBe(false)
  })

  it('matched variable names', () => {
    const vars = [
      // node output variables
      '{{#1749783300519.text#}}',
      '{{#1749783300519.llm.a#}}',
      '{{#1749783300519.llm.a.b.c#}}',
      '{{#1749783300519.llm.a#}}',
      // system variables
      '{{#sys.query#}}',
      // conversation variables
      '{{#conversation.aaa#}}',
      // env variables
      '{{#env.a#}}',
      // rag variables
      '{{#rag.1748945155129.a#}}',
      '{{#rag.shared.bbb#}}',
    ]
    vars.forEach((variable) => {
      expect(VAR_REGEX.test(variable)).toBe(true)
      resetReg()
    })
  })
})

describe('resolveLoopbackAwareApiPrefix', () => {
  const consoleApi = 'http://localhost:5001/console/api'

  it('keeps the configured prefix when page hostname matches the API hostname', () => {
    expect(resolveLoopbackAwareApiPrefix(consoleApi, 'localhost')).toBe(consoleApi)
  })

  it('mirrors the page hostname when the page is opened via a hosts alias', () => {
    expect(resolveLoopbackAwareApiPrefix(consoleApi, 'dify.jd.com')).toBe(
      'http://dify.jd.com:5001/console/api',
    )
    expect(resolveLoopbackAwareApiPrefix('http://localhost:5001/api', 'dify.jd.com')).toBe(
      'http://dify.jd.com:5001/api',
    )
  })

  it('aligns 127.0.0.1 pages with a localhost-configured API to keep cookies same-site', () => {
    expect(resolveLoopbackAwareApiPrefix(consoleApi, '127.0.0.1')).toBe(
      'http://127.0.0.1:5001/console/api',
    )
  })

  it('never rewrites non-loopback API origins such as production domains', () => {
    const prod = 'https://console-api.dify.ai/console/api'
    expect(resolveLoopbackAwareApiPrefix(prod, 'dify.jd.com')).toBe(prod)
    expect(resolveLoopbackAwareApiPrefix(prod, 'console.dify.ai')).toBe(prod)
  })

  it('falls back to the configured prefix when no page hostname is available (SSR)', () => {
    expect(resolveLoopbackAwareApiPrefix(consoleApi)).toBe(consoleApi)
  })

  it('preserves scheme and drops the port segment when the API has no explicit port', () => {
    expect(resolveLoopbackAwareApiPrefix('https://localhost/console/api', 'dify.jd.com')).toBe(
      'https://dify.jd.com/console/api',
    )
  })

  it('returns the original value unchanged for malformed prefixes', () => {
    expect(resolveLoopbackAwareApiPrefix('not-a-url', 'dify.jd.com')).toBe('not-a-url')
  })
})
