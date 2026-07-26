package cn.iocoder.yudao.module.mdm.service.paymethod;

import cn.hutool.core.collection.CollUtil;
import cn.hutool.core.util.StrUtil;
import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.common.util.object.BeanUtils;
import cn.iocoder.yudao.module.mdm.controller.admin.paymethod.vo.PayMethodImportExcelVO;
import cn.iocoder.yudao.module.mdm.controller.admin.paymethod.vo.PayMethodImportRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.paymethod.vo.PayMethodPageReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.paymethod.vo.PayMethodSaveReqVO;
import cn.iocoder.yudao.module.mdm.convert.paymethod.PayMethodConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.paymethod.PayMethodDO;
import cn.iocoder.yudao.module.mdm.dal.mysql.paymethod.PayMethodMapper;
import jakarta.annotation.Resource;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.validation.annotation.Validated;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;

import static cn.iocoder.yudao.framework.common.exception.util.ServiceExceptionUtil.exception;
import static cn.iocoder.yudao.module.mdm.enums.ErrorCodeConstants.*;

@Service
@Validated
public class PayMethodServiceImpl implements PayMethodService {

    @Resource
    private PayMethodMapper payMethodMapper;

    @Override
    public Long createPayMethod(PayMethodSaveReqVO createReqVO) {
        validatePayCodeUnique(null, createReqVO.getPayCode());
        PayMethodDO payMethod = PayMethodConvert.INSTANCE.convert(createReqVO);
        payMethodMapper.insert(payMethod);
        return payMethod.getId();
    }

    @Override
    public void updatePayMethod(PayMethodSaveReqVO updateReqVO) {
        validateExists(updateReqVO.getId());
        validatePayCodeUnique(updateReqVO.getId(), updateReqVO.getPayCode());
        PayMethodDO updateObj = PayMethodConvert.INSTANCE.convert(updateReqVO);
        payMethodMapper.updateById(updateObj);
    }

    @Override
    public void deletePayMethod(Long id) {
        validateExists(id);
        payMethodMapper.deleteById(id);
    }

    @Override
    public void deletePayMethodList(List<Long> ids) {
        payMethodMapper.deleteBatchIds(ids);
    }

    @Override
    public PayMethodDO getPayMethod(Long id) {
        return payMethodMapper.selectById(id);
    }

    @Override
    public PageResult<PayMethodDO> getPayMethodPage(PayMethodPageReqVO pageReqVO) {
        return payMethodMapper.selectPage(pageReqVO);
    }

    @Override
    public List<PayMethodDO> getPayMethodSimpleList() {
        return payMethodMapper.selectList();
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public PayMethodImportRespVO importPayMethodList(List<PayMethodImportExcelVO> importList, boolean updateSupport) {
        if (CollUtil.isEmpty(importList)) {
            throw exception(PAY_METHOD_IMPORT_LIST_IS_EMPTY);
        }

        PayMethodImportRespVO respVO = PayMethodImportRespVO.builder()
                .createPayCodes(new ArrayList<>())
                .updatePayCodes(new ArrayList<>())
                .failurePayCodes(new LinkedHashMap<>())
                .build();
        AtomicInteger index = new AtomicInteger(1);
        importList.forEach(importPayMethod -> {
            int currentIndex = index.getAndIncrement();
            if (StrUtil.isBlank(importPayMethod.getPayCode())) {
                respVO.getFailurePayCodes().put("第 " + currentIndex + " 行", "支付编码不能为空");
                return;
            }

            PayMethodDO existPayMethod = payMethodMapper.selectByPayCode(importPayMethod.getPayCode());
            if (existPayMethod == null) {
                PayMethodDO payMethod = BeanUtils.toBean(importPayMethod, PayMethodDO.class);
                payMethodMapper.insert(payMethod);
                respVO.getCreatePayCodes().add(importPayMethod.getPayCode());
                return;
            }
            if (!updateSupport) {
                respVO.getFailurePayCodes().put(importPayMethod.getPayCode(), "支付编码已存在");
                return;
            }
            PayMethodDO updatePayMethod = BeanUtils.toBean(importPayMethod, PayMethodDO.class);
            updatePayMethod.setId(existPayMethod.getId());
            payMethodMapper.updateById(updatePayMethod);
            respVO.getUpdatePayCodes().add(importPayMethod.getPayCode());
        });
        return respVO;
    }

    private void validateExists(Long id) {
        if (payMethodMapper.selectById(id) == null) {
            throw exception(PAY_METHOD_NOT_EXISTS);
        }
    }

    private void validatePayCodeUnique(Long id, String payCode) {
        PayMethodDO existing = payMethodMapper.selectByPayCode(payCode);
        if (existing != null && !existing.getId().equals(id)) {
            throw exception(PAY_METHOD_CODE_DUPLICATE, payCode);
        }
    }

}
