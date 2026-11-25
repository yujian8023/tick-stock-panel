/**
 * 蜡烛仔矢量内核 —— 由 brand-2026/mascot 的 SVG 生成器移植为 TS 纯函数。
 *
 * 单张 viewBox 400×420; 渐变/滤镜 id 带实例后缀, 同页多实例不串色。
 * 输出为 SVG 字符串, 由 Mascot.tsx 注入容器; 动画类名见 mascot.module.css。
 * 语义纪律: 仅站内姿态(招手/叉腰/放大镜/欢呼/加载/待机), 不含金币与上升箭头。
 */
export type MascotPose = 'idle' | 'wave' | 'hips' | 'magnifier' | 'cheer' | 'loading'
export type MascotExpr =
  | 'wink' | 'squint' | 'laugh' | 'focus' | 'surprise' | 'worry' | 'sleepy' | 'cool' | 'bashful'
export type MascotAntenna = 'ball' | 'taper' | 'double'
export type MascotFinish = 'glossy' | 'matte'

let uidCounter = 0

export function renderMascotSVG(
  expr: MascotExpr = 'wink',
  pose: MascotPose = 'idle',
  finish: MascotFinish = 'glossy',
  forceBlink = false,
  antenna: MascotAntenna = 'ball',
  candleLit = false,
): string {
    const uid = 'm' + (++uidCounter);
    const isGlossy = finish === 'glossy';

    // Body colors
    const bodyBase = isGlossy
      ? `<radialGradient id="${uid}_body" cx="30%" cy="22%" r="78%">
           <stop offset="0%" stop-color="#FF6D52"/>
           <stop offset="28%" stop-color="#EB4033"/>
           <stop offset="70%" stop-color="#D8392E"/>
           <stop offset="100%" stop-color="#9E1E16"/>
         </radialGradient>`
      : `<linearGradient id="${uid}_body" x1="15%" y1="10%" x2="85%" y2="95%">
           <stop offset="0%" stop-color="#E84B3E"/>
           <stop offset="55%" stop-color="#D8392E"/>
           <stop offset="100%" stop-color="#B5271E"/>
         </linearGradient>`;

    const limbGrad = `<linearGradient id="${uid}_limb" x1="20%" y1="0%" x2="80%" y2="100%">
      <stop offset="0%" stop-color="#EF4B3E"/>
      <stop offset="55%" stop-color="#D8392E"/>
      <stop offset="100%" stop-color="#9B1D15"/>
    </linearGradient>`;

    const shoeGrad = `<radialGradient id="${uid}_shoe" cx="35%" cy="30%" r="70%">
      <stop offset="0%" stop-color="#F75548"/>
      <stop offset="55%" stop-color="#D8392E"/>
      <stop offset="100%" stop-color="#8C1811"/>
    </radialGradient>`;

    const coinGrad = `<radialGradient id="${uid}_coin" cx="35%" cy="30%" r="70%">
      <stop offset="0%" stop-color="#FFF099"/>
      <stop offset="45%" stop-color="#F7C643"/>
      <stop offset="100%" stop-color="#C98A12"/>
    </radialGradient>`;

    const arrowGrad = `<linearGradient id="${uid}_arrow" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#FF654D"/>
      <stop offset="60%" stop-color="#E2392D"/>
      <stop offset="100%" stop-color="#A61F16"/>
    </linearGradient>`;

    // Eyes helper
    function drawRoundEye(cx: number, cy: number, r = 18) {
      if (forceBlink) {
        return `<path d="M ${cx - r + 2} ${cy + 2} Q ${cx} ${cy - 10} ${cx + r - 2} ${cy + 2}" fill="none" stroke="#2D1512" stroke-width="6.5" stroke-linecap="round"/>`;
      }
      return `
        <g>
          <circle cx="${cx}" cy="${cy}" r="${r}" fill="#2D1512"/>
          <ellipse cx="${cx}" cy="${cy + 3}" rx="${r * 0.85}" ry="${r * 0.72}" fill="#3D1C17"/>
          <circle cx="${cx - r * 0.32}" cy="${cy - r * 0.34}" r="${r * 0.32}" fill="#FFFFFF"/>
          <circle cx="${cx + r * 0.28}" cy="${cy + r * 0.16}" r="${r * 0.15}" fill="#FFFFFF" opacity="0.9"/>
        </g>
      `;
    }

    function drawSquintEye(cx: number, cy: number, w = 18) {
      return `
        <g>
          <path d="M ${cx - w} ${cy + 4} Q ${cx} ${cy - 15} ${cx + w} ${cy + 4}" fill="none" stroke="#2D1512" stroke-width="7.5" stroke-linecap="round"/>
          ${isGlossy ? `<path d="M ${cx - w * 0.55} ${cy - 3} Q ${cx} ${cy - 11} ${cx + w * 0.45} ${cy - 4}" fill="none" stroke="#6B3C35" stroke-width="2" stroke-linecap="round" opacity="0.7"/>` : ''}
        </g>
      `;
    }

    // Face layer
    let eyesSVG = '';
    let mouthSVG = '';
    let extraFaceSVG = '';

    const leftEyeX = 158, rightEyeX = 242, eyeY = 200;

    if (expr === 'wink') {
      eyesSVG = drawSquintEye(leftEyeX, eyeY, 17) + drawRoundEye(rightEyeX, eyeY, 18.5);
      mouthSVG = `
        <path d="M 180 223 Q 200 227 220 223 Q 222 250 200 250 Q 178 250 180 223 Z" fill="#4C1512"/>
        <path d="M 185 224 Q 200 227 215 224 Q 212 232 200 232 Q 188 232 185 224 Z" fill="#FFFFFF"/>
        <ellipse cx="200" cy="244" rx="11" ry="6.5" fill="#F88B83"/>
      `;
    } else if (expr === 'squint') {
      eyesSVG = drawSquintEye(leftEyeX, eyeY, 18) + drawSquintEye(rightEyeX, eyeY, 18);
      mouthSVG = `
        <path d="M 176 221 Q 200 225 224 221 Q 226 253 200 253 Q 174 253 176 221 Z" fill="#4C1512"/>
        <path d="M 182 222 Q 200 225 218 222 Q 214 231 200 231 Q 186 231 182 222 Z" fill="#FFFFFF"/>
        <ellipse cx="200" cy="246" rx="13" ry="7.5" fill="#F88B83"/>
      `;
    } else if (expr === 'laugh') {
      eyesSVG = drawRoundEye(leftEyeX, eyeY, 18.5) + drawRoundEye(rightEyeX, eyeY, 18.5);
      mouthSVG = `
        <path d="M 177 222 Q 200 226 223 222 Q 225 252 200 252 Q 175 252 177 222 Z" fill="#4C1512"/>
        <path d="M 183 223 Q 200 226 217 223 Q 214 231 200 231 Q 186 231 183 223 Z" fill="#FFFFFF"/>
        <ellipse cx="200" cy="245" rx="12" ry="7" fill="#F88B83"/>
      `;
    } else if (expr === 'focus') {
      eyesSVG = `
        <path d="M ${leftEyeX - 15} ${eyeY - 9} L ${leftEyeX + 12} ${eyeY - 4}" stroke="#2D1512" stroke-width="5" stroke-linecap="round"/>
        <rect x="${leftEyeX - 15}" y="${eyeY - 2}" width="28" height="11" rx="5.5" fill="#2D1512"/>
        <circle cx="${leftEyeX - 6}" cy="${eyeY + 2}" r="2.6" fill="#FFFFFF"/>
        <path d="M ${rightEyeX + 15} ${eyeY - 9} L ${rightEyeX - 12} ${eyeY - 4}" stroke="#2D1512" stroke-width="5" stroke-linecap="round"/>
        <rect x="${rightEyeX - 13}" y="${eyeY - 2}" width="28" height="11" rx="5.5" fill="#2D1512"/>
        <circle cx="${rightEyeX - 4}" cy="${eyeY + 2}" r="2.6" fill="#FFFFFF"/>
      `;
      mouthSVG = `<path d="M 189 233 Q 200 235 211 233" fill="none" stroke="#2D1512" stroke-width="5" stroke-linecap="round"/>`;
    } else if (expr === 'surprise') {
      eyesSVG = drawRoundEye(leftEyeX, eyeY - 2, 19.5) + drawRoundEye(rightEyeX, eyeY - 2, 19.5);
      mouthSVG = `
        <ellipse cx="200" cy="236" rx="11" ry="13.5" fill="#4C1512"/>
        <ellipse cx="200" cy="242" rx="6.5" ry="5" fill="#F88B83"/>
      `;
    } else if (expr === 'worry') {
      eyesSVG = `
        <path d="M ${leftEyeX - 15} ${eyeY - 12} Q ${leftEyeX} ${eyeY - 20} ${leftEyeX + 12} ${eyeY - 17}" fill="none" stroke="#2D1512" stroke-width="4.5" stroke-linecap="round"/>
        <path d="M ${rightEyeX - 12} ${eyeY - 17} Q ${rightEyeX} ${eyeY - 20} ${rightEyeX + 15} ${eyeY - 12}" fill="none" stroke="#2D1512" stroke-width="4.5" stroke-linecap="round"/>
        ${drawRoundEye(leftEyeX, eyeY + 2, 15.5)}
        ${drawRoundEye(rightEyeX, eyeY + 2, 15.5)}
      `;
      mouthSVG = `<path d="M 183 238 Q 192 230 200 237 Q 208 244 217 236" fill="none" stroke="#2D1512" stroke-width="5" stroke-linecap="round"/>`;
    } else if (expr === 'cool') {
      // Cool sunglasses expression (Scheme 7)
      eyesSVG = `
        <g>
          <rect x="134" y="184" width="52" height="28" rx="8" fill="#18181B" stroke="#4B4B55" stroke-width="2"/>
          <rect x="214" y="184" width="52" height="28" rx="8" fill="#18181B" stroke="#4B4B55" stroke-width="2"/>
          <path d="M 186 194 L 214 194" stroke="#18181B" stroke-width="5" stroke-linecap="round"/>
          <path d="M 142 190 L 154 206" stroke="#FFFFFF" stroke-width="3" stroke-linecap="round" opacity="0.45"/>
          <path d="M 222 190 L 234 206" stroke="#FFFFFF" stroke-width="3" stroke-linecap="round" opacity="0.45"/>
        </g>
      `;
      mouthSVG = `<path d="M 186 232 Q 204 242 220 227" fill="none" stroke="#2D1512" stroke-width="5" stroke-linecap="round"/>`;
    } else if (expr === 'bashful') {
      // Bashful smiling eyes + extra rosy blush (Scheme 3)
      eyesSVG = drawSquintEye(leftEyeX, eyeY, 17) + drawSquintEye(rightEyeX, eyeY, 17);
      mouthSVG = `<path d="M 189 230 Q 200 239 211 230" fill="none" stroke="#2D1512" stroke-width="4.8" stroke-linecap="round"/>`;
      extraFaceSVG = `
        <ellipse cx="141" cy="223" rx="22" ry="14" fill="#FF8A80" opacity="0.55"/>
        <ellipse cx="259" cy="223" rx="22" ry="14" fill="#FF8A80" opacity="0.55"/>
      `;
    } else if (expr === 'sleepy') {
      eyesSVG = `
        <path d="M ${leftEyeX - 16} ${eyeY + 2} Q ${leftEyeX} ${eyeY + 12} ${leftEyeX + 16} ${eyeY + 2}" fill="none" stroke="#2D1512" stroke-width="5.5" stroke-linecap="round"/>
        <path d="M ${rightEyeX - 16} ${eyeY + 2} Q ${rightEyeX} ${eyeY + 12} ${rightEyeX + 16} ${eyeY + 2}" fill="none" stroke="#2D1512" stroke-width="5.5" stroke-linecap="round"/>
      `;
      mouthSVG = `<ellipse cx="200" cy="233" rx="6" ry="7.5" fill="#4C1512"/>`;
      extraFaceSVG = `
        <g opacity="0.88">
          <circle cx="215" cy="222" r="10" fill="#E3F2FD" stroke="#90CAF9" stroke-width="1.8"/>
          <circle cx="212" cy="218" r="2.8" fill="#FFFFFF"/>
        </g>
      `;
    }

    // Cheeks (always present, hallmark of the character!)
    const cheeksSVG = `
      <g>
        <ellipse cx="141" cy="223" rx="16" ry="10.5" fill="#F6A299" opacity="0.92"/>
        <circle cx="136" cy="219" r="2" fill="#FFFFFF" opacity="0.75"/>
        <circle cx="143" cy="218" r="1.3" fill="#FFFFFF" opacity="0.65"/>
        <ellipse cx="259" cy="223" rx="16" ry="10.5" fill="#F6A299" opacity="0.92"/>
        <circle cx="254" cy="219" r="2" fill="#FFFFFF" opacity="0.75"/>
        <circle cx="261" cy="218" r="1.3" fill="#FFFFFF" opacity="0.65"/>
      </g>
    `;

    // Mitten-hand helper matching the sculpted chibi hands in the reference images
    function drawMittenHand(
      x: number,
      y: number,
      angle = 0,
      flipX = false,
      mode: 'fist' | 'open' | 'grip' | 'cup' = 'fist',
    ) {
      const sx = flipX ? -1 : 1;
      if (mode === 'open') {
        // Ultra-smooth blind-box mitten: thumb gently tucked & seamlessly blended into the plump rounded palm
        return `
          <g transform="translate(${x}, ${y}) rotate(${angle}) scale(${sx}, 1)">
            <path d="M -7 12
                     C -12 10, -14 4, -14 -1
                     C -16 -4, -16 -9, -12 -11
                     C -10 -12, -8 -10, -7 -8
                     C -5 -15, 1 -18, 8 -16
                     C 15 -14, 17 -4, 15 5
                     C 13 12, 3 15, -7 12 Z"
                  fill="url(#${uid}_shoe)" stroke="#8C1811" stroke-width="1.1" stroke-linejoin="round"/>
            <!-- Soft, subtle crease blending thumb into palm -->
            <path d="M -8 -6 Q -6 -1 -2 1" fill="none" stroke="#8C1811" stroke-width="1.4" stroke-linecap="round" opacity="0.62"/>
            ${isGlossy ? `<ellipse cx="4" cy="-7" rx="6" ry="3.4" transform="rotate(-18 4 -7)" fill="#FF9C8F" opacity="0.58"/>` : ''}
          </g>
        `;
      }
      if (mode === 'grip') {
        // Gripping hand wrapping around an arrow shaft or handle (thumb in front, curled fingers)
        return `
          <g transform="translate(${x}, ${y}) rotate(${angle}) scale(${sx}, 1)">
            <!-- Curled fingers on outer side -->
            <rect x="-11" y="-11" width="23" height="22" rx="10" fill="url(#${uid}_shoe)"/>
            <!-- Finger crease lines -->
            <path d="M 2 -5 Q 9 -5 10 -1" fill="none" stroke="#8C1811" stroke-width="1.6" stroke-linecap="round" opacity="0.75"/>
            <path d="M 2 3 Q 9 3 10 7" fill="none" stroke="#8C1811" stroke-width="1.6" stroke-linecap="round" opacity="0.75"/>
            <!-- Plump thumb wrapping across front -->
            <path d="M -12 3 C -15 -6, -6 -13, 2 -9 C 7 -6, 6 2, -1 5 C -6 7, -10 6, -12 3 Z" fill="url(#${uid}_shoe)" stroke="#8C1811" stroke-width="1.3"/>
            ${isGlossy ? `<ellipse cx="-4" cy="-5" rx="4.5" ry="2.4" transform="rotate(-20 -4 -5)" fill="#FF9C8F" opacity="0.6"/>` : ''}
          </g>
        `;
      }
      if (mode === 'cup') {
        // Cupping hand cradling the bottom of the gold coin (Ref 1 left hand)
        return `
          <g transform="translate(${x}, ${y}) rotate(${angle}) scale(${sx}, 1)">
            <path d="M -17 -2 C -21 -10, -14 -17, -7 -12 C -4 -10, -2 -5, 0 -2 C 5 -2, 13 -4, 15 2 C 17 9, 8 15, -3 14 C -12 13, -15 6, -17 -2 Z" fill="url(#${uid}_shoe)"/>
            <!-- Crease between thumb and curled palm -->
            <path d="M -9 -7 Q -2 -1 5 -1" fill="none" stroke="#8C1811" stroke-width="1.8" stroke-linecap="round" opacity="0.8"/>
            ${isGlossy ? `
              <ellipse cx="-12" cy="-8" rx="3.2" ry="2" transform="rotate(-30 -12 -8)" fill="#FF9C8F" opacity="0.6"/>
              <ellipse cx="4" cy="6" rx="5.5" ry="2.5" fill="#FF9C8F" opacity="0.45"/>
            ` : ''}
          </g>
        `;
      }
      // Default: Chubby mitten fist with tucked thumb (Ref 2 hands on hips!)
      return `
        <g transform="translate(${x}, ${y}) rotate(${angle}) scale(${sx}, 1)">
          <!-- Main rounded fist -->
          <path d="M -12 -8 C -15 2, -11 13, 0 13 C 10 13, 15 5, 13 -5 C 11 -12, 1 -14, -6 -11 Z" fill="url(#${uid}_shoe)"/>
          <!-- Distinct tucked thumb on inner/top side -->
          <path d="M 3 -11 C 11 -14, 17 -7, 13 0 C 10 5, 3 4, 0 0" fill="url(#${uid}_shoe)" stroke="#8C1811" stroke-width="1.6" stroke-linecap="round"/>
          <!-- Knuckle crease -->
          <path d="M -8 2 Q -2 6 5 4" fill="none" stroke="#8C1811" stroke-width="1.4" stroke-linecap="round" opacity="0.55"/>
          ${isGlossy ? `<ellipse cx="-3" cy="-5" rx="5" ry="2.6" transform="rotate(-18 -3 -5)" fill="#FF9C8F" opacity="0.55"/>` : ''}
        </g>
      `;
    }

    // Arms & Props layer (viewer's left = character's right, viewer's right = character's left)
    let leftArmSVG = '';
    let rightArmSVG = '';
    let frontPropsSVG = '';

    if (pose === 'idle') {
      leftArmSVG = `
        <g>
          <path d="M 110 242 Q 96 274 100 296" fill="none" stroke="url(#${uid}_limb)" stroke-width="18" stroke-linecap="round"/>
          ${drawMittenHand(100, 299, 8, false, 'fist')}
        </g>
      `;
      rightArmSVG = `
        <g>
          <path d="M 290 242 Q 304 274 300 296" fill="none" stroke="url(#${uid}_limb)" stroke-width="18" stroke-linecap="round"/>
          ${drawMittenHand(300, 299, -8, true, 'fist')}
        </g>
      `;

    } else if (pose === 'hips') {
      // Both arms akimbo (叉腰) with sculpted mitten fists and proud sway
      leftArmSVG = `
        <g class="hips-arm-l">
          <path d="M 110 240 Q 74 268 103 289" fill="none" stroke="url(#${uid}_limb)" stroke-width="19" stroke-linecap="round"/>
          ${drawMittenHand(106, 289, 12, false, 'fist')}
        </g>
      `;
      rightArmSVG = `
        <g class="hips-arm-r">
          <path d="M 290 240 Q 326 268 297 289" fill="none" stroke="url(#${uid}_limb)" stroke-width="19" stroke-linecap="round"/>
          ${drawMittenHand(294, 289, -12, true, 'fist')}
        </g>
      `;
    } else if (pose === 'wave') {
      leftArmSVG = `
        <g>
          <path d="M 110 244 Q 88 268 102 292" fill="none" stroke="url(#${uid}_limb)" stroke-width="18" stroke-linecap="round"/>
          ${drawMittenHand(105, 292, 10, false, 'fist')}
        </g>
      `;
      rightArmSVG = `
        <g class="wave-arm-r">
          <path d="M 290 236 Q 324 210 330 176" fill="none" stroke="url(#${uid}_limb)" stroke-width="18" stroke-linecap="round"/>
          <g class="wave-wrist-r">
            ${drawMittenHand(331, 171, 14, false, 'open')}
          </g>
          <g class="wave-arcs">
            <path d="M 352 158 Q 361 170 353 182" fill="none" stroke="#D8392E" stroke-width="3.5" stroke-linecap="round"/>
            <path d="M 362 152 Q 373 170 363 188" fill="none" stroke="#FF6B52" stroke-width="3" stroke-linecap="round" opacity="0.8"/>
            <path d="M 309 156 Q 302 167 308 178" fill="none" stroke="#D8392E" stroke-width="3" stroke-linecap="round" opacity="0.75"/>
          </g>
        </g>
      `;
    } else if (pose === 'cheer') {
      leftArmSVG = `
        <g class="cheer-arm-l">
          <path d="M 110 230 Q 76 196 78 158" fill="none" stroke="url(#${uid}_limb)" stroke-width="18" stroke-linecap="round"/>
          ${drawMittenHand(77, 152, -16, true, 'open')}
        </g>
      `;
      rightArmSVG = `
        <g class="cheer-arm-r">
          <path d="M 290 230 Q 324 196 322 158" fill="none" stroke="url(#${uid}_limb)" stroke-width="18" stroke-linecap="round"/>
          ${drawMittenHand(323, 152, 16, false, 'open')}
        </g>
      `;
    } else if (pose === 'magnifier') {
      leftArmSVG = `
        <g>
          <path d="M 110 245 Q 84 268 102 292" fill="none" stroke="url(#${uid}_limb)" stroke-width="18" stroke-linecap="round"/>
          ${drawMittenHand(105, 292, 10, false, 'fist')}
        </g>
      `;
      rightArmSVG = `
        <g class="mag-scan-group">
          <path d="M 290 252 Q 312 252 320 234" fill="none" stroke="url(#${uid}_limb)" stroke-width="19" stroke-linecap="round"/>
        </g>
      `;
      frontPropsSVG = `
        <g class="mag-scan-group" filter="url(#${uid}_softshadow)">
          <!-- Back layer: upright thumb on the LEFT side of the handle + lower palm -->
          <ellipse cx="310" cy="222" rx="8.5" ry="13.5" transform="rotate(-8 310 222)" fill="url(#${uid}_shoe)"/>
          <ellipse cx="322" cy="238" rx="14" ry="11" fill="#9E1D15"/>
          ${isGlossy ? `<ellipse cx="308" cy="216" rx="3.2" ry="5" transform="rotate(-8 308 216)" fill="#FF9C8F" opacity="0.45"/>` : ''}

          <!-- Middle layer: 3D Magnifying Glass tilted ~20deg -->
          <g transform="translate(332, 194) rotate(20)">
            <!-- Handle shadow + main handle -->
            <rect x="-8" y="13" width="12" height="46" rx="6" fill="#18181B"/>
            <rect x="-6" y="12" width="12" height="46" rx="6" fill="#2E2E35" stroke="#4B4B55" stroke-width="1"/>
            <!-- Lens rim + glass -->
            <circle cx="-1.5" cy="-10" r="24.5" fill="#18181B"/>
            <circle cx="0" cy="-11" r="24" fill="#E3F2FD" fill-opacity="0.6" stroke="#2E2E35" stroke-width="7.5"/>
            <path d="M -12 -21 Q -4 -27 6 -23" fill="none" stroke="#FFFFFF" stroke-width="3.2" stroke-linecap="round"/>
          </g>

          <!-- Front layer: plump smooth mitten fingers wrapping across front-right of handle -->
          <g transform="translate(329, 229) rotate(20)">
            <ellipse cx="2" cy="0" rx="14.5" ry="16.5" fill="url(#${uid}_shoe)" stroke="#8C1811" stroke-width="1.2"/>
            ${isGlossy ? `<ellipse cx="5" cy="-7" rx="5.5" ry="3.5" transform="rotate(28 5 -7)" fill="#FFA899" opacity="0.65"/>` : ''}
          </g>
        </g>
      `;

    } else if (pose === 'loading') {
      // Brisk trotting arms + antenna radar pulse + bouncing loading dots
      leftArmSVG = `
        <g class="load-arm-l">
          <path d="M 110 245 Q 82 262 92 288" fill="none" stroke="url(#${uid}_limb)" stroke-width="18" stroke-linecap="round"/>
          ${drawMittenHand(94, 289, 14, false, 'fist')}
        </g>
      `;
      rightArmSVG = `
        <g class="load-arm-r">
          <path d="M 290 245 Q 318 262 308 288" fill="none" stroke="url(#${uid}_limb)" stroke-width="18" stroke-linecap="round"/>
          ${drawMittenHand(306, 289, -14, true, 'fist')}
        </g>
      `;
      frontPropsSVG = `
        <!-- Antenna radar signal arcs -->
        <g class="load-signal">
          <path d="M 237 32 Q 246 42 240 54" fill="none" stroke="#D8392E" stroke-width="2.8" stroke-linecap="round"/>
          <path d="M 246 26 Q 258 40 250 58" fill="none" stroke="#D8392E" stroke-width="2.5" stroke-linecap="round" opacity="0.65"/>
        </g>
        <!-- Bouncing loading dots (...) -->
        <g>
          <circle class="load-dot-1" cx="272" cy="70" r="5.5" fill="#D8392E"/>
          <circle class="load-dot-2" cx="290" cy="70" r="5.5" fill="#D8392E"/>
          <circle class="load-dot-3" cx="308" cy="70" r="5.5" fill="#D8392E"/>
        </g>
      `;
    }

    return `
      <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 420">
        <defs>
          ${bodyBase}
          ${limbGrad}
          ${shoeGrad}
          ${coinGrad}
          ${arrowGrad}
          <linearGradient id="${uid}_gloss" x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stop-color="#FFFFFF" stop-opacity="0.45"/>
            <stop offset="45%" stop-color="#FFFFFF" stop-opacity="0.08"/>
            <stop offset="100%" stop-color="#FFFFFF" stop-opacity="0"/>
          </linearGradient>
          <filter id="${uid}_softshadow" x="-15%" y="-15%" width="130%" height="130%">
            <feDropShadow dx="0" dy="8" stdDeviation="8" flood-color="#7A1811" flood-opacity="0.18"/>
          </filter>
        </defs>

        <!-- Ground Shadow -->
        <ellipse class="mascot-shadow" cx="200" cy="392" rx="88" ry="14" fill="#2A0B08" opacity="0.20"/>

        <g class="mascot-body-group">
          <!-- Lower Shadow Legs & Smooth Blind-Box Feet (zero jagged sole strokes) -->
          <g>
            <!-- Left Leg & Smooth Shoe -->
            <g class="${pose === 'loading' ? 'load-leg-l' : ''}">
              <!-- Short sturdy cylindrical leg -->
              <path d="M 146 334 L 172 334 L 173 366 L 145 366 Z" fill="url(#${uid}_limb)"/>
              <rect x="145" y="334" width="27" height="10" fill="#7D140E" opacity="0.35"/>
              <!-- Smooth 3D rounded shoe dome with clean anti-aliased bottom -->
              <path d="M 131 371
                       C 131 355, 141 348, 153.5 348
                       C 166 348, 176 355, 176 371
                       C 176 380, 167 384, 153.5 384
                       C 140 384, 131 380, 131 371 Z"
                    fill="url(#${uid}_shoe)"/>
              <path d="M 145 352 Q 158 346 171 354" fill="none" stroke="#7D140E" stroke-width="1.6" stroke-linecap="round" opacity="0.48"/>
              ${isGlossy ? `<ellipse cx="151" cy="361" rx="8.5" ry="5.5" transform="rotate(-10 151 361)" fill="#FF9C8F" opacity="0.58"/>` : ''}
            </g>

            <!-- Right Leg & Smooth Shoe -->
            <g class="${pose === 'loading' ? 'load-leg-r' : ''}">
              <!-- Short sturdy leg angled slightly outward -->
              <path d="M 224 334 L 250 334 L 257 366 L 231 366 Z" fill="url(#${uid}_limb)"/>
              <path d="M 224 334 L 250 334 L 252 344 L 226 344 Z" fill="#7D140E" opacity="0.35"/>
              <!-- Smooth 3D rounded shoe dome with clean anti-aliased bottom -->
              <path d="M 227 371
                       C 227 355, 237 348, 249.5 348
                       C 262 348, 272 355, 272 371
                       C 272 380, 263 384, 249.5 384
                       C 236 384, 227 380, 227 371 Z"
                    fill="url(#${uid}_shoe)"/>
              <path d="M 231 354 Q 244 346 257 352" fill="none" stroke="#7D140E" stroke-width="1.6" stroke-linecap="round" opacity="0.48"/>
              <path d="M 259 354 Q 268 361 268 372" fill="none" stroke="#FF9248" stroke-width="2.4" stroke-linecap="round" opacity="${isGlossy ? '0.68' : '0.30'}"/>
              ${isGlossy ? `<ellipse cx="249" cy="361" rx="8.5" ry="5.5" transform="rotate(10 249 361)" fill="#FF9C8F" opacity="0.55"/>` : ''}
            </g>
          </g>

          <!-- Arms behind/side -->
          ${leftArmSVG}
          ${rightArmSVG}

          <!-- Upper Shadow Antenna / 呆毛 (5 selectable styles) -->
          <g class="mascot-antenna">
            ${(() => {
              if (antenna === 'taper') {
                return `
                  <path d="M 194 102 C 194 74, 204 52, 226 42 C 229 41, 231 44, 228 47 C 213 58, 206 76, 206 102 Z" fill="url(#${uid}_shoe)"/>
                  ${isGlossy ? `<path d="M 198 92 Q 202 64 221 48" fill="none" stroke="#FF9285" stroke-width="2.6" stroke-linecap="round" opacity="0.7"/>` : ''}
                `;
              }
              if (antenna === 'double') {
                return `
                  <!-- Main curved ahoge -->
                  <path d="M 195 102 C 195 72, 206 49, 228 40 C 231 39, 232 42, 229 45 C 214 56, 206 76, 206 102 Z" fill="url(#${uid}_shoe)"/>
                  <!-- Secondary smaller ahoge -->
                  <path d="M 195 102 C 191 80, 182 65, 169 59 C 166 58, 166 62, 169 64 C 179 71, 186 84, 188 102 Z" fill="url(#${uid}_shoe)"/>
                  ${isGlossy ? `<path d="M 199 90 Q 203 62 222 46" fill="none" stroke="#FF9285" stroke-width="2.4" stroke-linecap="round" opacity="0.7"/>` : ''}
                `;
              }

              // Default: 'ball' (original reference look)
              return `
                <path d="M 200 100 Q 198 62 222 46" fill="none" stroke="#C9281E" stroke-width="11" stroke-linecap="round"/>
                <path d="M 200 100 Q 198 62 222 46" fill="none" stroke="#FF5E4A" stroke-width="5" stroke-linecap="round" transform="translate(-1.5, -1)"/>
                <circle cx="224" cy="45" r="7.5" fill="url(#${uid}_shoe)"/>
                ${isGlossy ? `<circle cx="221.5" cy="42.5" r="2.5" fill="#FFB2A6" opacity="0.85"/>` : ''}
              `;
            })()}
            ${candleLit ? `
              <g class="candle-flame-flicker">
                <ellipse cx="224" cy="26" rx="22" ry="26" fill="#FFB800" opacity="0.28"/>
                <path d="M 224 44 C 213 44, 211 28, 224 12 C 237 28, 235 44, 224 44 Z" fill="#FF8A00" stroke="#D95D00" stroke-width="1.4"/>
                <path d="M 224 41 C 218 41, 217 32, 224 22 C 231 32, 230 41, 224 41 Z" fill="#FFF066"/>
              </g>
            ` : ''}
          </g>

          <!-- Main Body: Solid Bullish Candlestick Rounded Rectangle -->
          <g filter="url(#${uid}_softshadow)">
            <rect x="108" y="96" width="184" height="244" rx="44" ry="44" fill="url(#${uid}_body)"/>
            <!-- Rim highlight -->
            <rect x="110" y="98" width="180" height="240" rx="42" ry="42" fill="none" stroke="#FF8875" stroke-width="2.2" opacity="${isGlossy ? '0.65' : '0.28'}"/>
            <!-- Glossy resin specular sheen -->
            ${isGlossy ? `
              <path d="M 118 148 Q 118 106 164 106 L 230 106 Q 175 118 142 162 Q 124 185 118 220 Z" fill="url(#${uid}_gloss)"/>
              <ellipse cx="144" cy="126" rx="18" ry="6" transform="rotate(-24 144 126)" fill="#FFFFFF" opacity="0.32"/>
            ` : ''}
          </g>

          <!-- Face Layer -->
          <g>
            ${cheeksSVG}
            ${eyesSVG}
            ${mouthSVG}
            ${extraFaceSVG}
          </g>

          <!-- Front Props -->
          ${frontPropsSVG}

        </g>
      </svg>
    `;
  }
