import {useState} from 'react'
import {LockKeyhole} from 'lucide-react'
import {brokers, fmt} from './policy'
import demo from './reviews.json'

const cases: Record<string, string> = {
  partial: '부분 조회', complete: '전체 조회', unavailable: '권한 없음',
}
const reasons: Record<string, string> = {
  timeout: '시간 초과', read_denied: '조회 권한 없음',
}
const names: Record<string, string> = {kis: brokers[0], nh: brokers[1]}
const amount = (value: number | null) => value === null ? '미확인' : fmt(value)
const asOf = new Intl.DateTimeFormat('ko-KR', {
  timeZone: 'Asia/Seoul', dateStyle: 'medium', timeStyle: 'short', hour12: false,
}).format(new Date(demo.asOf))

export function BalanceDemo() {
  const [index, select] = useState(0)
  const review = demo.cases[index]
  return <article className="demo" aria-labelledby="demo-title">
    <header>
      <div>
        <h2 id="demo-title">가상 잔고 조회 <span className="tag">모의 예시</span></h2>
        <small>등록한 계좌와 무관한 예시입니다. <time dateTime={demo.asOf}>{asOf} KST 기준</time></small>
      </div>
      <div role="group" aria-label="조회 사례">
        {demo.cases.map(({status}, i) =>
          <button key={status} aria-pressed={index === i} onClick={() => select(i)}>
            {cases[status]}
          </button>
        )}
      </div>
    </header>
    <div aria-live="polite" aria-atomic="true">
      <table aria-label="모의 계좌별 잔고">
        <thead><tr><th scope="col">모의 계좌</th><th scope="col">예정액</th><th scope="col">조회 잔고</th></tr></thead>
        <tbody>
          {review.accounts.map(({broker, id, planned, balance, reason}) =>
            <tr key={broker + ':' + id}>
              <th scope="row">{names[broker]} · {id.toUpperCase()}</th>
              <td>{fmt(planned)}</td>
              <td><b>{amount(balance)}</b>
                {reason && <small className="error">{reasons[reason]}</small>}
              </td>
            </tr>
          )}
        </tbody>
        <tfoot><tr><th scope="row" colSpan={2}>조회 잔고 합계</th><td>{amount(review.total)}</td></tr></tfoot>
      </table>
      {review.total === null && <p>모든 잔고가 확인돼야 합계를 표시합니다.</p>}
    </div>
    <p className="note"><LockKeyhole/> 주문 및 위험 확대 차단</p>
  </article>
}
